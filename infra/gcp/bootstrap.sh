#!/usr/bin/env bash
#
# One-time GCP setup for the DE portal. Read it before running: it creates
# billable resources (a VM, a static IP, a bucket) and IAM bindings in two
# projects. Re-running it is safe; existing resources are left as they are.
#
#   infra/gcp/bootstrap.sh --dry-run   check what exists (read-only) and print what a real
#                                      run would change; change nothing
#   infra/gcp/bootstrap.sh             create what is missing
#
# Part A runs in barkr-de-portal (hosts the VM, images, secret, WIF).
# Part B runs in barker-365316 (keeps Cloud SQL and the bucket) and needs IAM
#   admin there.
# Part C prints the DNS record and the GitHub Environment settings to add.
#
# After this, every release goes through .github/workflows/ci-cd.yml; the first
# deploy installs Docker, gcsfuse and the Ops Agent on the VM (infra/vm/provision.sh).
#
# Prerequisites: `gcloud auth login` as someone who can administer both
# projects; both projects exist with billing enabled.
#
# Override any default below with an environment variable, e.g.
#   VM_MACHINE_TYPE=e2-standard-4 ALERT_EMAIL=data-eng@barkr.ai infra/gcp/bootstrap.sh
set -euo pipefail

PROJECT="${PROJECT:-barkr-de-portal}"
DATA_PROJECT="${DATA_PROJECT:-barker-365316}"
REGION="${REGION:-us-central1}"
ZONE="${ZONE:-us-central1-a}"
INSTANCE="${INSTANCE:-de-portal}"
VM_MACHINE_TYPE="${VM_MACHINE_TYPE:-e2-standard-2}"
BOOT_DISK_GB="${BOOT_DISK_GB:-50}"
NETWORK="${NETWORK:-de-portal-net}"
SUBNET_RANGE="${SUBNET_RANGE:-10.10.0.0/24}"
REPOSITORY="${REPOSITORY:-de-portal}"
BUCKET="${BUCKET:-barkr-de-portal-runtime}"
SOURCE_BUCKET="${SOURCE_BUCKET:-barkr-proprietary-data}" # final datasets the portal lists as Existing files (read-only)
SQL_INSTANCE="${SQL_INSTANCE:-barker}"
SECRET="${SECRET:-de-portal-db-password}"
PORTAL_HOSTNAME="${PORTAL_HOSTNAME:-de-portal.barkr.ai}"
GH_REPO="${GH_REPO:-projectbarker/barkr-de-portal}"
POOL="${POOL:-github}"
PROVIDER="${PROVIDER:-barkr-de-portal}"
ALERT_EMAIL="${ALERT_EMAIL:-}" # optional: email for the "VM disk over 80%" alert

VM_SA="de-portal-vm@${PROJECT}.iam.gserviceaccount.com"
DEPLOY_SA="gha-deployer@${PROJECT}.iam.gserviceaccount.com"
ADDRESS="${INSTANCE}-ip"
TAG="$INSTANCE"

DRY_RUN=false
case "${1:-}" in
  --dry-run) DRY_RUN=true ;;
  "") ;;
  *) echo "usage: $0 [--dry-run]" >&2; exit 2 ;;
esac

section() { printf '\n==> %s\n' "$*"; }
run() {
  printf '+ %s\n' "$*" >&2
  if ! $DRY_RUN; then "$@"; fi
}
# True when the resource exists. A describe is read-only, so dry runs check too
# and print only what a real run would create.
exists() {
  local arg previous="" name=""
  for arg in "$@"; do
    if [[ "$previous" == describe ]]; then name="$arg"; fi
    previous="$arg"
  done
  if "$@" >/dev/null 2>&1; then
    printf '  (exists, kept) %s\n' "$name" >&2
    return 0
  fi
  return 1
}
FOLLOW_UPS=()
bind_quietly() { run "$@" --condition=None >/dev/null; }

# ---------------------------------------------------------------- Part A ----
if $DRY_RUN; then echo "DRY RUN: nothing is changed. Lines starting with + are what a real run would do."; fi
echo "Account: $(gcloud config get-value account 2>/dev/null)"
section "Part A: $PROJECT"
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')"

section "APIs"
run gcloud services enable --project="$PROJECT" \
  compute.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com \
  iamcredentials.googleapis.com sts.googleapis.com sqladmin.googleapis.com iap.googleapis.com \
  oslogin.googleapis.com logging.googleapis.com monitoring.googleapis.com

section "Service accounts"
exists gcloud iam service-accounts describe "$VM_SA" --project="$PROJECT" \
  || run gcloud iam service-accounts create de-portal-vm --project="$PROJECT" \
       --display-name="DE portal VM (runs the portal, Cloud SQL proxy, bucket mount)"
exists gcloud iam service-accounts describe "$DEPLOY_SA" --project="$PROJECT" \
  || run gcloud iam service-accounts create gha-deployer --project="$PROJECT" \
       --display-name="GitHub Actions deployer (WIF, no keys)"
# Container logs (gcplogs) and Ops Agent metrics.
for role in roles/logging.logWriter roles/monitoring.metricWriter; do
  bind_quietly gcloud projects add-iam-policy-binding "$PROJECT" --member="serviceAccount:$VM_SA" --role="$role"
done

section "Artifact Registry"
exists gcloud artifacts repositories describe "$REPOSITORY" --location="$REGION" --project="$PROJECT" \
  || run gcloud artifacts repositories create "$REPOSITORY" --project="$PROJECT" --location="$REGION" \
       --repository-format=docker --description="DE portal images, tagged by commit SHA"
POLICY="$(mktemp)"
trap 'rm -f "$POLICY"' EXIT
cat >"$POLICY" <<'JSON'
[
  {"name": "keep-recent", "action": {"type": "Keep"}, "mostRecentVersions": {"keepCount": 10}},
  {"name": "delete-old", "action": {"type": "Delete"}, "condition": {"olderThan": "30d"}}
]
JSON
run gcloud artifacts repositories set-cleanup-policies "$REPOSITORY" --project="$PROJECT" --location="$REGION" \
  --policy="$POLICY" --no-dry-run
run gcloud artifacts repositories add-iam-policy-binding "$REPOSITORY" --project="$PROJECT" --location="$REGION" \
  --member="serviceAccount:$VM_SA" --role=roles/artifactregistry.reader
run gcloud artifacts repositories add-iam-policy-binding "$REPOSITORY" --project="$PROJECT" --location="$REGION" \
  --member="serviceAccount:$DEPLOY_SA" --role=roles/artifactregistry.writer

section "Secret Manager (value comes from the GitHub secret DB_PASSWORD on each deploy)"
exists gcloud secrets describe "$SECRET" --project="$PROJECT" \
  || run gcloud secrets create "$SECRET" --project="$PROJECT" --replication-policy=automatic
run gcloud secrets add-iam-policy-binding "$SECRET" --project="$PROJECT" \
  --member="serviceAccount:$VM_SA" --role=roles/secretmanager.secretAccessor
# The deployer compares the value before adding a version, then pins that version.
for role in roles/secretmanager.secretVersionAdder roles/secretmanager.secretAccessor roles/secretmanager.viewer; do
  run gcloud secrets add-iam-policy-binding "$SECRET" --project="$PROJECT" \
    --member="serviceAccount:$DEPLOY_SA" --role="$role"
done

section "Network: a dedicated VPC, HTTPS open, SSH only through IAP"
exists gcloud compute networks describe "$NETWORK" --project="$PROJECT" \
  || run gcloud compute networks create "$NETWORK" --project="$PROJECT" --subnet-mode=custom
exists gcloud compute networks subnets describe "$NETWORK-$REGION" --region="$REGION" --project="$PROJECT" \
  || run gcloud compute networks subnets create "$NETWORK-$REGION" --project="$PROJECT" --region="$REGION" \
       --network="$NETWORK" --range="$SUBNET_RANGE" --enable-private-ip-google-access
exists gcloud compute firewall-rules describe "$INSTANCE-allow-https" --project="$PROJECT" \
  || run gcloud compute firewall-rules create "$INSTANCE-allow-https" --project="$PROJECT" --network="$NETWORK" \
       --direction=INGRESS --allow=tcp:80,tcp:443,udp:443 --source-ranges=0.0.0.0/0 --target-tags="$TAG"
exists gcloud compute firewall-rules describe "$INSTANCE-allow-iap-ssh" --project="$PROJECT" \
  || run gcloud compute firewall-rules create "$INSTANCE-allow-iap-ssh" --project="$PROJECT" --network="$NETWORK" \
       --direction=INGRESS --allow=tcp:22 --source-ranges=35.235.240.0/20 --target-tags="$TAG"
exists gcloud compute addresses describe "$ADDRESS" --region="$REGION" --project="$PROJECT" \
  || run gcloud compute addresses create "$ADDRESS" --project="$PROJECT" --region="$REGION"

section "VM $INSTANCE ($VM_MACHINE_TYPE, ${BOOT_DISK_GB} GB boot disk; app files live in the bucket)"
exists gcloud compute instances describe "$INSTANCE" --zone="$ZONE" --project="$PROJECT" \
  || run gcloud compute instances create "$INSTANCE" --project="$PROJECT" --zone="$ZONE" \
       --machine-type="$VM_MACHINE_TYPE" \
       --image-family=debian-12 --image-project=debian-cloud \
       --boot-disk-size="${BOOT_DISK_GB}GB" --boot-disk-type=pd-balanced \
       --subnet="$NETWORK-$REGION" --address="$ADDRESS" --tags="$TAG" \
       --service-account="$VM_SA" --scopes=cloud-platform \
       --metadata=enable-oslogin=TRUE \
       --shielded-secure-boot --shielded-vtpm --shielded-integrity-monitoring \
       --deletion-protection --labels=app=de-portal

section "Deployer: push images, then release over IAP SSH (OS Login)"
bind_quietly gcloud projects add-iam-policy-binding "$PROJECT" --member="serviceAccount:$DEPLOY_SA" --role=roles/compute.viewer
bind_quietly gcloud projects add-iam-policy-binding "$PROJECT" --member="serviceAccount:$DEPLOY_SA" --role=roles/iap.tunnelResourceAccessor
run gcloud compute instances add-iam-policy-binding "$INSTANCE" --project="$PROJECT" --zone="$ZONE" \
  --member="serviceAccount:$DEPLOY_SA" --role=roles/compute.osAdminLogin
# OS Login on a VM that runs as a service account requires actAs on that account, scoped to it.
run gcloud iam service-accounts add-iam-policy-binding "$VM_SA" --project="$PROJECT" \
  --member="serviceAccount:$DEPLOY_SA" --role=roles/iam.serviceAccountUser

section "Workload Identity Federation"
exists gcloud iam workload-identity-pools describe "$POOL" --location=global --project="$PROJECT" \
  || run gcloud iam workload-identity-pools create "$POOL" --project="$PROJECT" --location=global \
       --display-name="GitHub Actions"
# ---------------------------------------------------------------------------
# THE ATTRIBUTE CONDITION BELOW IS A SECURITY CONTROL, NOT BOILERPLATE.
#
# token.actions.githubusercontent.com issues OIDC tokens for EVERY GitHub
# Actions workflow in existence. Without this condition, anyone could create a
# repository, mint a token and impersonate the deployer, which can push images
# and get root on the portal VM. It pins this repository AND the main branch,
# the only branch that deploys. Do not relax it.
# ---------------------------------------------------------------------------
exists gcloud iam workload-identity-pools providers describe "$PROVIDER" --workload-identity-pool="$POOL" \
       --location=global --project="$PROJECT" \
  || run gcloud iam workload-identity-pools providers create-oidc "$PROVIDER" --project="$PROJECT" \
       --location=global --workload-identity-pool="$POOL" --display-name="$GH_REPO" \
       --issuer-uri="https://token.actions.githubusercontent.com" \
       --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.ref=assertion.ref" \
       --attribute-condition="assertion.repository=='${GH_REPO}' && assertion.ref=='refs/heads/main'"
run gcloud iam service-accounts add-iam-policy-binding "$DEPLOY_SA" --project="$PROJECT" \
  --role=roles/iam.workloadIdentityUser \
  --member="principalSet://iam.googleapis.com/projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${POOL}/attribute.repository/${GH_REPO}"

if [[ -n "$ALERT_EMAIL" ]]; then
  section "Alert: VM disk over 80% (Ops Agent metric, emailed to $ALERT_EMAIL)"
  if $DRY_RUN; then
    echo "+ create notification channel for $ALERT_EMAIL and the alert policy (Cloud Monitoring API)"
  else
    TOKEN="$(gcloud auth print-access-token)"
    API="https://monitoring.googleapis.com/v3/projects/$PROJECT"
    policy_name="DE portal VM disk over 80%"
    existing="$(curl -fsS -H "Authorization: Bearer $TOKEN" "$API/alertPolicies")"
    if ! grep -qF "\"$policy_name\"" <<<"$existing"; then
      channel="$(curl -fsS -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' "$API/notificationChannels" \
        -d "{\"type\":\"email\",\"displayName\":\"DE portal alerts\",\"labels\":{\"email_address\":\"$ALERT_EMAIL\"}}" \
        | python3 -c 'import json, sys; print(json.load(sys.stdin)["name"])')"
      curl -fsS -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' "$API/alertPolicies" -d @- >/dev/null <<JSON
{
  "displayName": "$policy_name",
  "combiner": "OR",
  "conditions": [{
    "displayName": "Boot disk more than 80% used",
    "conditionThreshold": {
      "filter": "resource.type = \"gce_instance\" AND metric.type = \"agent.googleapis.com/disk/percent_used\" AND metric.label.state = \"used\" AND metadata.system_labels.name = \"$INSTANCE\"",
      "comparison": "COMPARISON_GT",
      "thresholdValue": 80,
      "duration": "600s",
      "aggregations": [{"alignmentPeriod": "300s", "perSeriesAligner": "ALIGN_MEAN"}]
    }
  }],
  "notificationChannels": ["$channel"]
}
JSON
      echo "    created"
    else
      echo "    (exists)"
    fi
  fi
fi

# ---------------------------------------------------------------- Part B ----
section "Part B: $DATA_PROJECT (Cloud SQL and Cloud Storage stay here)"

section "Bucket gs://$BUCKET: every file the portal keeps"
# Hierarchical namespace makes the portal's atomic file and folder renames
# atomic in the bucket too (it rules out object versioning, so soft delete is
# the recovery path for deleted or overwritten files).
exists gcloud storage buckets describe "gs://$BUCKET" --project="$DATA_PROJECT" \
  || run gcloud storage buckets create "gs://$BUCKET" --project="$DATA_PROJECT" --location="$REGION" \
       --uniform-bucket-level-access --public-access-prevention --enable-hierarchical-namespace \
       --soft-delete-duration=30d
# objectUser to read and write; bucketViewer so gcsfuse can see the bucket's layout.
for role in roles/storage.objectUser roles/storage.bucketViewer; do
  run gcloud storage buckets add-iam-policy-binding "gs://$BUCKET" \
    --member="serviceAccount:$VM_SA" --role="$role" >/dev/null
done

section "Bucket gs://$SOURCE_BUCKET: read access for Existing files; the Pending folders to add and move out, the Final_Dataset folders to add to"
# The Run page lists <Asset>/Final_Dataset/*.json and <Asset>/Pending/*.json and copies the chosen file into a run.
# "Send to Pending" adds a file whose SOT validation passed, still to be loaded, to <Asset>/Pending/; "Send to
# Final_Dataset" adds one whose every record a run loaded to <Asset>/Final_Dataset/, and "Move to Final_Dataset" does
# the same for a loaded Pending file, then removes that Pending file (only while it holds the bytes the run loaded).
# So the Pending folders get objectUser (add and remove) and the Final_Dataset folders objectCreator, which can only
# create objects (never read, replace or delete one); the portal also asks Cloud Storage never to replace a file
# (ifGenerationMatch=0). Conditions need uniform bucket-level access, which this bucket has. A condition may hold at
# most 12 logical operators, so there is one per subfolder (eight prefixes, seven ||). Keep the folders in step with
# SourceBucket.ASSET_FOLDERS.
# Needs Storage Admin on the bucket; without it, carry on.
if ! run gcloud storage buckets add-iam-policy-binding "gs://$SOURCE_BUCKET" \
    --member="serviceAccount:$VM_SA" --role=roles/storage.objectViewer >/dev/null; then
  echo "    !! Could not grant read access to gs://$SOURCE_BUCKET (needs Storage Admin on it)." >&2
  FOLLOW_UPS+=("Someone with Storage Admin on gs://$SOURCE_BUCKET runs:
   gcloud storage buckets add-iam-policy-binding gs://$SOURCE_BUCKET --member=serviceAccount:$VM_SA --role=roles/storage.objectViewer")
fi
for subfolder in Pending Final_Dataset; do
  PREFIXES=""
  for folder in Artwork Watch Jewelry Card Car Jet Memorabilia GPU; do
    PREFIXES+="${PREFIXES:+ || }resource.name.startsWith('projects/_/buckets/${SOURCE_BUCKET}/objects/${folder}/${subfolder}/')"
  done
  if [[ $subfolder == Pending ]]; then
    ROLE=roles/storage.objectUser; TITLE=de-portal-pending; ACCESS="add files to and remove moved files from"
  else
    ROLE=roles/storage.objectCreator; TITLE=de-portal-add-only-final-dataset; ACCESS="add files to"
  fi
  CONDITION="expression=${PREFIXES},title=${TITLE},description=DE portal VM: ${ACCESS} the ${subfolder} folders only"
  if ! run gcloud storage buckets add-iam-policy-binding "gs://$SOURCE_BUCKET" \
      --member="serviceAccount:$VM_SA" --role="$ROLE" --condition="$CONDITION" >/dev/null; then
    echo "    !! Could not grant access to the $subfolder folders of gs://$SOURCE_BUCKET (needs Storage Admin on it)." >&2
    FOLLOW_UPS+=("Someone with Storage Admin on gs://$SOURCE_BUCKET runs:
   gcloud storage buckets add-iam-policy-binding gs://$SOURCE_BUCKET --member=serviceAccount:$VM_SA --role=$ROLE --condition=\"$CONDITION\"")
  fi
done

section "Cloud SQL $DATA_PROJECT:$REGION:$SQL_INSTANCE: client access for the VM, this instance only"
SQL_CONDITION="expression=resource.type == 'sqladmin.googleapis.com/Instance' && resource.name == 'projects/${DATA_PROJECT}/instances/${SQL_INSTANCE}',title=de-portal-sql-${SQL_INSTANCE},description=DE portal VM: only the ${SQL_INSTANCE} instance"
# Needs Project IAM Admin (or Owner) on the data project. Without it, carry on
# and say who has to run the one command.
if ! run gcloud projects add-iam-policy-binding "$DATA_PROJECT" --member="serviceAccount:$VM_SA" \
    --role=roles/cloudsql.client --condition="$SQL_CONDITION" >/dev/null; then
  echo "    !! Could not grant Cloud SQL access (needs Project IAM Admin on $DATA_PROJECT)." >&2
  FOLLOW_UPS+=("Someone with Project IAM Admin on $DATA_PROJECT runs:
   gcloud projects add-iam-policy-binding $DATA_PROJECT --member=serviceAccount:$VM_SA --role=roles/cloudsql.client --condition=\"$SQL_CONDITION\"")
fi

# ---------------------------------------------------------------- Part C ----
IP="$(gcloud compute addresses describe "$ADDRESS" --region="$REGION" --project="$PROJECT" --format='value(address)' 2>/dev/null || true)"
IP="${IP:-<the static IP, created by a real run>}"
if ((${#FOLLOW_UPS[@]})); then
  printf '\n==> Not finished; still needed:\n'
  printf '   %s\n' "${FOLLOW_UPS[@]}"
fi
cat <<EOF

==> Done. Three things remain.

1. DNS: add an A record   ${PORTAL_HOSTNAME}  ->  ${IP}
   Caddy on the VM gets the HTTPS certificate once this resolves.

2. GitHub: Settings > Environments > production. Allow only the main branch to
   deploy (and add a required reviewer if you want one). Then set these
   VARIABLES (identifiers, not secrets), for example with:

   gh variable set --env production --repo ${GH_REPO} GCP_PROJECT_ID --body '${PROJECT}'
   gh variable set --env production --repo ${GH_REPO} GCP_REGION --body '${REGION}'
   gh variable set --env production --repo ${GH_REPO} GCE_ZONE --body '${ZONE}'
   gh variable set --env production --repo ${GH_REPO} GCE_INSTANCE --body '${INSTANCE}'
   gh variable set --env production --repo ${GH_REPO} GCP_WIF_PROVIDER --body 'projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${POOL}/providers/${PROVIDER}'
   gh variable set --env production --repo ${GH_REPO} GCP_DEPLOY_SERVICE_ACCOUNT --body '${DEPLOY_SA}'
   gh variable set --env production --repo ${GH_REPO} ARTIFACT_REPOSITORY --body '${REPOSITORY}'
   gh variable set --env production --repo ${GH_REPO} PORTAL_HOSTNAME --body '${PORTAL_HOSTNAME}'
   gh variable set --env production --repo ${GH_REPO} CLOUD_SQL_CONNECTION_NAME --body '${DATA_PROJECT}:${REGION}:${SQL_INSTANCE}'
   gh variable set --env production --repo ${GH_REPO} DB_PASSWORD_SECRET --body '${SECRET}'
   gh variable set --env production --repo ${GH_REPO} RUNTIME_BUCKET --body '${BUCKET}'
   gh variable set --env production --repo ${GH_REPO} DB_NAME --body '<database>'
   gh variable set --env production --repo ${GH_REPO} DB_USER --body '<database user>'

   and the one SECRET (prompts for the value; never put it on a command line):

   gh secret set --env production --repo ${GH_REPO} DB_PASSWORD

   There is deliberately no service-account key anywhere. WIF replaces it.

3. Merge development into main. The deploy job pushes the tested image, installs
   Docker, gcsfuse and the Ops Agent on the VM on its first run, and starts the
   portal. Create the first admin with the one-time key:

   gcloud storage cat gs://${BUCKET}/runtime/auth/setup-token.txt

When the first deploy works, retire the old setup in ${DATA_PROJECT}: the WIF
pool de-portal-github, the de-portal-deployer and de-portal-publisher service
accounts, and the de-portal Artifact Registry repository. Also remove the
repository-level variables and the cloud-build environment in GitHub.
EOF
