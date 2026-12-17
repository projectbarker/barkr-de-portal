#!/usr/bin/env bash
# Refresh the vendored third-party skills in .claude/skills from their upstream repositories.
#
#   scripts/update-vendored-skills.sh                      # every skill, each repo at its HEAD
#   scripts/update-vendored-skills.sh --ref main           # resolve this ref in every repo instead
#   scripts/update-vendored-skills.sh cloud-sql-basics     # only the named skills
#
# Each skill folder is replaced with a fresh copy fetched as a tarball through `gh api`.
# A skill folder without a licence file gets its repository's top-level LICENSE. The
# script prints the commit SHAs to paste into .claude/skills/THIRD_PARTY.md.
#
# Skill files become instructions to Claude: read the whole diff before committing it.
set -euo pipefail

usage() {
  sed -n '2,12p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

REF=""
ONLY=""
while (($#)); do
  case "$1" in
    --ref)
      REF="${2:?--ref needs a branch, tag or commit}"
      shift 2
      ;;
    -h | --help)
      usage
      exit 0
      ;;
    -*)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
    *)
      ONLY="$ONLY $1"
      shift
      ;;
  esac
done

command -v gh >/dev/null 2>&1 || {
  echo "The GitHub CLI (gh) is required." >&2
  exit 1
}

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SKILLS_DIR="$ROOT/.claude/skills"

# name|owner/repo|path of the skill folder inside that repository
SKILLS=(
  "angular-developer|angular/skills|angular-developer"
  "compute-vm-creation|google/skills|skills/cloud/compute-vm-creation"
  "compute-log-troubleshooting|google/skills|skills/cloud/compute-log-troubleshooting"
  "cloud-sql-basics|google/skills|skills/cloud/cloud-sql-basics"
  "google-cloud-storage-fuse|google/skills|skills/cloud/google-cloud-storage-fuse"
  "google-cloud-storage-basics|google/skills|skills/cloud/google-cloud-storage-basics"
  "cloud-logging-query-generation|google/skills|skills/cloud/cloud-logging-query-generation"
  "supabase-postgres-best-practices|supabase/agent-skills|skills/supabase-postgres-best-practices"
  "webapp-testing|anthropics/skills|skills/webapp-testing"
)

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# Downloads owner/repo once at the requested ref into $WORK and prints the extracted folder.
fetch_repo() {
  local repo="$1"
  local key="${repo//\//__}"
  local dir="$WORK/$key"
  if [[ ! -d "$dir" ]]; then
    local sha
    sha="$(gh api "repos/$repo/commits/${REF:-HEAD}" --jq .sha)"
    echo "Fetching $repo at $sha" >&2
    mkdir -p "$dir"
    gh api "repos/$repo/tarball/$sha" >"$WORK/$key.tar.gz"
    tar -xzf "$WORK/$key.tar.gz" -C "$dir" --strip-components=1
    printf '%s\n' "$sha" >"$WORK/$key.sha"
  fi
  printf '%s\n' "$dir"
}

mkdir -p "$SKILLS_DIR"
updated=0
summary=""
for entry in "${SKILLS[@]}"; do
  IFS='|' read -r name repo path <<<"$entry"
  if [[ -n "$ONLY" && " $ONLY " != *" $name "* ]]; then
    continue
  fi

  repo_dir="$(fetch_repo "$repo")"
  src="$repo_dir/$path"
  if [[ ! -f "$src/SKILL.md" ]]; then
    echo "No SKILL.md at $repo/$path; the upstream layout changed. Nothing was replaced for $name." >&2
    exit 1
  fi

  rm -rf "${SKILLS_DIR:?}/$name"
  cp -R "$src" "$SKILLS_DIR/$name"
  if [[ -z "$(find "$SKILLS_DIR/$name" -maxdepth 1 -iname 'licen[cs]e*' -print -quit)" && -f "$repo_dir/LICENSE" ]]; then
    cp "$repo_dir/LICENSE" "$SKILLS_DIR/$name/LICENSE"
  fi

  sha="$(cat "$WORK/${repo//\//__}.sha")"
  summary="$summary$(printf '%-34s %-22s %s' "$name" "$repo" "$sha")"$'\n'
  updated=$((updated + 1))
done

if ((updated == 0)); then
  echo "No skill matched:$ONLY" >&2
  exit 1
fi

printf '\nUpdated %d skill(s). Pinned commits for .claude/skills/THIRD_PARTY.md:\n%s' "$updated" "$summary"
cat <<'EOF'

Next:
  1. Update the commit and date columns in .claude/skills/THIRD_PARTY.md.
  2. Review every change before committing (these files become instructions to Claude):
       git status --short .claude/skills
       git diff .claude/skills
  3. Check new or changed scripts and any new instructions (installs, network calls,
     telemetry, "always"/"never" rules) against this repository's CLAUDE.md files.
EOF
