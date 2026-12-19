# Running on a Hyper-V VM

A small Ubuntu Server VM is a good home for the stack: it stays up when your laptop sleeps, and checkpoints make experiments cheap to undo.

**Clock.** Hyper-V VMs that are paused, saved or restored from a checkpoint wake up with the wrong time, and TLS certificates and Tailscale both reject a bad clock. `chrony-hyperv.conf` makes chrony follow the Hyper-V host clock and step the time whenever it's more than a second out:

```bash
sudo apt install chrony
sudo cp chrony-hyperv.conf /etc/chrony/conf.d/hyperv.conf
sudo systemctl restart chrony && chronyc sources
```

**Deploys.** Let CI publish the API image to GitHub Container Registry and pull it on the VM with `./deploy.sh --pull`. If you automate that with a self-hosted GitHub Actions runner, only do it from a **private** repository: on a public repo, pull requests from anyone could run code on your VM.

**Backups.** Run `backup.sh` from a systemd timer, keep only the GPG *public* key on the VM, and copy the encrypted files somewhere else.
