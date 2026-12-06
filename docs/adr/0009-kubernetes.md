# ADR-0009: Kubernetes via kind + Kustomize in CI; demo hosting decided later

Status: Proposed (Gate 5) · Date: 2026-12-05

## Context
The user wants Kubernetes experience. For one API, one worker and one database it adds little runtime value (honest assessment, research/platform-stack.md).

## Decision
Kustomize manifests (base plus dev and ci overlays). The namespace enforces Pod Security `restricted`. Pods run non-root with a read-only root filesystem, drop all capabilities, have resource limits and use gRPC/HTTP probes. NetworkPolicies are default-deny. A GitHub Actions job creates a kind cluster, deploys, smoke-tests REST and gRPC, proves a forbidden connection is blocked, and runs `trivy config`. No managed cluster is used unless it is verified free and the user approves.

## Alternatives considered
Helm (templating overhead for one app). k3d or minikube (kind is the most common in CI). Managed K8s: no verified $0 option, and Oracle OKE terms are UNVERIFIED.

## Consequences
About 6–8 h added. It produces reviewable security artifacts, and it is in scope for the MVP only if approved at Gate 5.
