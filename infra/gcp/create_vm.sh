#!/usr/bin/env bash
# Create the worker VM. You run this on the Mac (gcloud logged in, project selected).
# p3-workers already exists: this is for rebuilds. It does nothing if the VM is there.
#
#   bash infra/gcp/create_vm.sh
#
# Then copy bootstrap.sh to the VM and run it (see infra/gcp/README.md).
set -euo pipefail

VM="${VM:-p3-workers}"
ZONE="${ZONE:-northamerica-northeast2-a}"   # Toronto
MACHINE="${MACHINE:-e2-standard-2}"         # 2 vCPU / 8 GB; resize option: e2-highmem-2

if gcloud compute instances describe "$VM" --zone "$ZONE" >/dev/null 2>&1; then
  echo "$VM already exists in $ZONE; nothing to do."
  exit 0
fi

# Ubuntu 22.04 x86_64, 30 GB disk, Shielded VM. No firewall rules are added: the VM only
# makes outbound connections (Aiven, Hugging Face, GitHub); SSH uses the default rule.
gcloud compute instances create "$VM" \
  --zone "$ZONE" \
  --machine-type "$MACHINE" \
  --image-family ubuntu-2204-lts \
  --image-project ubuntu-os-cloud \
  --boot-disk-size 30GB \
  --boot-disk-type pd-balanced \
  --shielded-secure-boot --shielded-vtpm --shielded-integrity-monitoring \
  --labels app=p3

echo "Created $VM. Next: follow infra/gcp/README.md (copy bootstrap.sh to the VM and run it)."
