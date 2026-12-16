#!/usr/bin/env bash
# One-time preparation of a fresh Ubuntu 24.04 server (Oracle Cloud Ampere A1, or any Ubuntu VM).
# Run as the default user, from the cloned repository:
#   sudo deploy/prod/setup-server.sh
# Safe to run again. It installs Docker (official repository), turns on automatic security updates,
# adds swap, hardens SSH, opens ports 80/443 in the host firewall, creates the data folders and the
# nightly backup job. It does not touch your SSH keys or the cloud firewall (do that in the console).
set -euo pipefail
. "$(dirname "$0")/common.sh"
[ "$(id -u)" = 0 ] || die "run with sudo"
. /etc/os-release
[ "$ID" = ubuntu ] || die "written for Ubuntu (found $ID)"

say "system updates"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get upgrade -yq
apt-get install -yq ca-certificates curl git gnupg unattended-upgrades iptables-persistent

say "automatic security updates"
cat >/etc/apt/apt.conf.d/20auto-upgrades <<'CONF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
CONF

if ! command -v docker >/dev/null; then
	say "Docker from download.docker.com"
	install -m 0755 -d /etc/apt/keyrings
	curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
	chmod a+r /etc/apt/keyrings/docker.asc
	echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $VERSION_CODENAME stable" \
		>/etc/apt/sources.list.d/docker.list
	apt-get update -q
	apt-get install -yq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
systemctl enable --now docker

if ! grep -q /swapfile <<<"$(swapon --show)"; then
	say "4 GB swap (headroom for image builds)"
	fallocate -l 4G /swapfile
	chmod 600 /swapfile
	mkswap /swapfile
	swapon /swapfile
	grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >>/etc/fstab
fi

say "SSH: keys only, no root login"
cat >/etc/ssh/sshd_config.d/99-sightguard.conf <<'CONF'
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
CONF
sshd -t
systemctl reload ssh

say "host firewall: allow 80 and 443"
# Oracle's Ubuntu images ship iptables rules that end in REJECT; Oracle advises against ufw there.
for rule in "-p tcp --dport 80" "-p tcp --dport 443" "-p udp --dport 443"; do
	# shellcheck disable=SC2086  # the rule is meant to split into words
	iptables -C INPUT $rule -m state --state NEW -j ACCEPT 2>/dev/null \
		|| iptables -I INPUT 5 $rule -m state --state NEW -j ACCEPT
done
netfilter-persistent save

data_dir=$( [ -r "$ENV_FILE" ] && env_value SG_DATA_DIR || true )
data_dir=${data_dir:-/srv/sightguard}
say "data folders in $data_dir"
install -d -m 755 "$data_dir"
install -d -o 10001 -g 10001 -m 750 "$data_dir/blobs" "$data_dir/models"
install -d -m 700 "$data_dir/backups"

say "nightly backup at 03:15 UTC"
cat >/etc/cron.d/sightguard-backup <<CONF
15 3 * * * root $REPO_DIR/deploy/prod/backup.sh >>/var/log/sightguard-backup.log 2>&1
CONF
chmod 644 /etc/cron.d/sightguard-backup

say "done. Next: sudo deploy/prod/gen-secrets.sh"
