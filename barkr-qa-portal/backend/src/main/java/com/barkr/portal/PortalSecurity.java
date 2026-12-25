package com.barkr.portal;

import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.HttpMethod;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.config.annotation.method.configuration.EnableMethodSecurity;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.core.userdetails.UsernameNotFoundException;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.authentication.AnonymousAuthenticationFilter;
import org.springframework.security.web.authentication.UsernamePasswordAuthenticationFilter;
import org.springframework.security.web.context.HttpSessionSecurityContextRepository;
import org.springframework.web.filter.OncePerRequestFilter;

import java.io.IOException;
import java.util.concurrent.ConcurrentHashMap;

@Configuration
@EnableMethodSecurity
public class PortalSecurity {
    private final ConcurrentHashMap<String, Attempts> attempts = new ConcurrentHashMap<>();
    private record Attempts(int failures, long until) {}
    private String loginKey(HttpServletRequest request) {
        String name = String.valueOf(request.getParameter("username")).trim().toLowerCase(java.util.Locale.ROOT);
        return request.getRemoteAddr() + ":" + name.substring(0, Math.min(name.length(), 64));
    }
    @Bean org.springframework.security.crypto.password.PasswordEncoder passwordEncoder(PortalUsers users) { return users.passwordEncoder(); }
    static void message(HttpServletResponse response, int status, String message) throws IOException {
        response.setStatus(status); response.setContentType("application/json");
        new ObjectMapper().writeValue(response.getWriter(), java.util.Map.of("message", message));
    }

    @Bean SecurityFilterChain security(HttpSecurity http, PortalUsers users, ActivityLog activity) throws Exception {
        http.authorizeHttpRequests(authorize -> authorize
                .requestMatchers("/api/auth/session", "/api/auth/setup", "/api/auth/login", "/api/health").permitAll()
                .requestMatchers("/api/activity", "/api/activity/**", "/api/auth/users", "/api/auth/users/**", "/api/configuration/database", "/api/configuration/database/**", "/api/configuration/cloud-sql", "/api/pending", "/api/pending/**").hasRole("ADMIN")
                .requestMatchers(HttpMethod.PUT, "/api/configuration/mappings/**").hasRole("ADMIN")
                .requestMatchers("/api/**").authenticated().anyRequest().permitAll());
        http.formLogin(login -> login.loginPage("/login").loginProcessingUrl("/api/auth/login")
                .successHandler((request, response, auth) -> { attempts.remove(loginKey(request)); message(response, 200, "Signed in."); })
                .failureHandler((request, response, exception) -> {
                    long now = System.currentTimeMillis();
                    if (attempts.size() > 2048) attempts.entrySet().removeIf(entry -> entry.getValue().until < now);
                    if (attempts.size() < 4096) attempts.compute(loginKey(request), (key, previous) -> new Attempts(previous == null || previous.until < now ? 1 : previous.failures + 1, now + 900_000));
                    message(response, 401, "Incorrect username or password.");
                }).permitAll());
        http.logout(logout -> logout.logoutUrl("/api/auth/logout").invalidateHttpSession(true).deleteCookies("JSESSIONID")
                .logoutSuccessHandler((request, response, auth) -> message(response, 200, "Signed out.")));
        http.exceptionHandling(errors -> errors.authenticationEntryPoint((request, response, exception) -> message(response, 401, "Sign in to continue."))
                .accessDeniedHandler((request, response, exception) -> message(response, 403, "Access denied. Check your permissions or refresh and sign in again.")));
        http.requestCache(cache -> cache.disable());
        http.addFilterBefore(new OncePerRequestFilter() {
            @Override protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain) throws ServletException, IOException {
                if (request.getRequestURI().equals(request.getContextPath() + "/api/auth/login") && request.getMethod().equals("POST")) {
                    Attempts previous = attempts.get(loginKey(request));
                    if (previous != null && previous.until > System.currentTimeMillis() && previous.failures >= 5) {
                        message(response, 429, "Too many sign-in attempts. Try again in 15 minutes."); return;
                    }
                }
                chain.doFilter(request, response);
            }
        }, UsernamePasswordAuthenticationFilter.class);
        // Read current roles for each request, so revoking admin access takes effect in existing sessions.
        http.addFilterAfter(new OncePerRequestFilter() {
            @Override protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain) throws ServletException, IOException {
                var auth = SecurityContextHolder.getContext().getAuthentication();
                if (auth instanceof UsernamePasswordAuthenticationToken && auth.isAuthenticated()) {
                    try {
                        var current = users.loadUserByUsername(auth.getName());
                        if (!current.isEnabled()) throw new UsernameNotFoundException("Account disabled.");
                        var fresh = UsernamePasswordAuthenticationToken.authenticated(current.getUsername(), null, current.getAuthorities());
                        fresh.setDetails(auth.getDetails()); SecurityContextHolder.getContext().setAuthentication(fresh);
                        if (request.getSession(false) != null) request.getSession(false).setAttribute(HttpSessionSecurityContextRepository.SPRING_SECURITY_CONTEXT_KEY, SecurityContextHolder.getContext());
                    } catch (UsernameNotFoundException e) {
                        SecurityContextHolder.clearContext(); if (request.getSession(false) != null) request.getSession(false).invalidate();
                        message(response, 401, "This account is no longer active."); return;
                    }
                }
                chain.doFilter(request, response);
            }
        }, AnonymousAuthenticationFilter.class);
        http.addFilterBefore(new ActivityAuditFilter(activity), org.springframework.security.web.access.intercept.AuthorizationFilter.class);
        return http.build();
    }
}
