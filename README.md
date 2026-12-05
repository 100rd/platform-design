# Platform Design

Transaction analytics platform with ML-based scoring and algorithmic template mining across four transaction-heavy domains, deployed as a three-tier system: edge agents at client venues, UK bare-metal data centres for post-analysis and training, AWS for control plane and GitOps.

> **Roadmap**: [PLAN.md](PLAN.md) · [ROADMAP.md](ROADMAP.md)
> **Deep dives**: [docs/transaction-analytics/](docs/transaction-analytics/) · [57 ADRs](docs/adrs/README.md) · [Diagrams](docs/diagrams/overall.md)

### Reviewer Quick Tour

If you are reviewing this repository for platform architecture, IaC, or engineering depth, start here:

| Area | Entry Point | Scope in Repo |
|------|-------------|---------------|
| **Architecture Decisions** | [docs/adrs/README.md](docs/adrs/README.md) | 57 ADRs covering multi-account AWS, Cilium, Pod Identity, Kyverno/Cosign, OTel SLO-gating, supply-chain security |
| **Multi-Account / Multi-Region IaC** | [terraform/modules/](terraform/modules/) · [catalog/units/](catalog/units/) | 143 Terraform modules, 158 Terragrunt catalog units across 6 AWS accounts & 4 EU regions + UK bare-metal |
| **Platform Contracts (Human + Agent)** | [platform-contracts/README.md](platform-contracts/README.md) | Closed JSON Schema (Draft 2020-12) product & delivery contracts pinned by Git commit + SHA-256 index |
| **Agentic SRE / AI Operations** | [ai-sre/](ai-sre/) · [AI-SRE Diagram](docs/diagrams/ai-sre-architecture-diagram.png) | Python agentic SRE stack (agents, guardrails, MCP servers, memory, runbooks, Slack, pytest suite) |
| **Custom Go Controllers** | [dns-monitor/](dns-monitor/) · [failover-controller/](failover-controller/) | Go daemons for DNS health monitoring and state-machine automated failover |
| **CI/CD & Policy Gates** | [docs/ci-cd/README.md](docs/ci-cd/README.md) · [.github/workflows/](.github/workflows/) | 35 workflows: Terratest, Conftest/OPA, Checkov, tfsec, Infracost, Drift Detection, Zizmor, Gitleaks, Cosign |

---

## Purpose

This platform **analyses transactions; it does not execute them.** Clients run their own trading engines, bidders, insurance exchanges. We ingest their transaction streams, mine algorithmic templates from historical sessions, train small domain-specific models, and ship signed scoring artefacts back to their co-located hardware.

### Domains

| Domain | What we analyse | Workload shape |
|--------|-----------------|----------------|
| **HFT** | Trading session tape (trades, quotes, order book deltas) | Real-time scoring at edge (<20 ms), template mining end-of-day in UK |
| **Solana** | On-chain transactions, program calls, MEV patterns | Near-real-time scoring (<30 ms), batch analysis on account state snapshots |
| **Insurance exchange** | Quote/policy documents (PDF, XLS, JSON, XML) flowing through a contract marketplace | Document extraction + scoring at the exchange, template mining in UK |
| **RTB** | Bid requests and wins against an OpenRTB-style exchange | Sub-20 ms scoring at edge, aggregate analysis end-of-day in UK |

See [docs/transaction-analytics/00-domains.md](docs/transaction-analytics/00-domains.md) for per-domain data contracts and SLAs.

### Deployment Tiers

```
┌───────────────────────── Edge (client co-lo, UK + EU) ─────────────────────────┐
│  Real-time scoring agent — signed OCI image or raw binary                       │
│  TRT-LLM engine (Qwen 2.5 3B + LoRA)  +  Triton (XGBoost)  +  templates bundle  │
│  Redis hot feature cache                                                        │
│  Outbound: Kafka producer → telemetry reverse topic                             │
└──────────┬──────────────────────────────────────────────────────────────────────┘
           │ Kafka (transactions in) / Kafka (telemetry + heartbeat out)
           ▼
┌──────────────── UK bare-metal data centres (primary + standby) ────────────────┐
│  Talos Linux + Cluster API + Ansible (low-level config)                         │
│  GPU fleet: H100 (training) + H200 (batch inference, LLM-as-judge)              │
│  QuestDB (tick hot store)  ·  Iceberg on MinIO (cold archive)                   │
│  DuckDB / Trino (batch template mining)  ·  Qdrant (vector similarity)          │
│  Postgres (template + model registry, label store)                              │
│  Argilla (expert feedback UI for traders / scoring engineers)                   │
│  Airflow (training DAGs, event-triggered at 100k accumulated samples)           │
│  Multi-tenancy: namespace-per-tenant + NetworkPolicy + tenant-scoped encryption │
└──────────┬──────────────────────────────────────────────────────────────────────┘
           │ Artefact pull (signed OCI + binary + templates manifest)
           ▼
┌──────────────────────── AWS control plane (existing) ───────────────────────────┐
│  EKS + Karpenter (multi-region eu-central-1, eu-west-1/2/3)                     │
│  ArgoCD + Kargo (GitOps + progressive delivery)                                 │
│  Observability stack (Prometheus, Grafana, Loki, Tempo, OTel, Pyroscope)        │
│  LiteLLM gateway (multi-model serving, fallback, per-team auth)                 │
│  Model registry, CI/CD (GitHub Actions → signed OCI publish)                    │
└─────────────────────────────────────────────────────────────────────────────────┘
```

See [docs/transaction-analytics/01-architecture.md](docs/transaction-analytics/01-architecture.md) for the full tier breakdown.

---

## Overview

This repository contains the infrastructure, configuration, and tooling for the platform. It follows the Gruntwork Reference Architecture pattern for the AWS control plane (Terragrunt, multi-account, multi-region), extends to bare-metal via Talos + Cluster API for the UK DCs, and packages edge agents as signed OCI images plus raw-binary fallback.

### Key Capabilities

**Transaction analytics layer**
- **Domain-specific scoring** — Qwen 2.5 3B base + per-domain LoRA adapters served via vLLM multi-LoRA; XGBoost/LightGBM via Triton FIL for pure numeric features
- **Low-latency edge inference** — TRT-LLM engines with fp8 quantization + speculative decoding, <15 ms TTFT target on H200
- **Template mining** — Event-triggered retraining (threshold 100k accumulated samples per domain) on H100 cluster, output is a signed templates bundle shipped to edge
- **Expert feedback loop** — Argilla UI for traders/scoring engineers to flag suspicious transactions; labels feed Airflow retraining DAGs
- **LLM-as-judge eval** — Multi-model debate (teacher vs student vs independent judge) before new adapter is promoted to edge

**Infrastructure layer**
- **Multi-Account AWS Organization** — Management, network, non-prod, prod, and DR accounts with SCPs, SSO, and GuardDuty
- **Multi-Region Deployment** — 4 EU regions (eu-central-1, eu-west-1, eu-west-2, eu-west-3) for the AWS control plane
- **UK bare-metal** — Two Talos-managed clusters (primary + standby), Cluster API lifecycle, Ansible for firmware/NIC/kernel tuning
- **EKS with Karpenter** — Autoscaling with per-environment node pool profiles (x86, ARM64/Graviton, spot/on-demand)
- **GPU inference cluster** — p5.48xlarge (H100 SXM5), NVSwitch, WireGuard transparent encryption, NCCL > 400 GB/s, Volcano gang scheduling, DRA for fine-grained device allocation
- **Event-Driven Scaling** — KEDA, HPA defaults, Watermark Pod Autoscaler
- **GitOps Pipeline** — ArgoCD ApplicationSets with Kargo progressive delivery (extended to edge rollouts)
- **Observability** — Prometheus, Grafana, Loki, Tempo, OpenTelemetry, Pyroscope; DCGM for GPU; Kafka reverse-topic telemetry from edge
- **Security** — OPA/Gatekeeper, network policies, External Secrets Operator, Checkov scanning, Cilium WireGuard; SOC2-aligned (no PCI-DSS scope — no cardholder data processed)
- **DNS Failover** — Custom Go controllers for DNS monitoring and automated failover

> **Related products (not in this repo)**: *Omniscience* — an internal-engineer-facing platform intelligence / RAG product that reuses the LLM serving infrastructure here. Tracked separately.

---

## Architecture

### AWS Multi-Account Organization

```
Management Account (_org)
├── Security OU
├── Infrastructure OU
│   └── Network Account — Transit Gateway, VPN, Route53 Resolver
├── Workloads OU
│   └── NonProd OU
│       ├── Dev Account
│       └── Staging Account
└── Prod OU
    ├── Prod Account
    └── DR Account
```

### Platform Stack (per region)

Each environment/region deploys the following units via Terragrunt stacks:

```
vpc → tgw-attachment → eks → karpenter-iam → karpenter-controller → karpenter-nodepools
                        ├── keda
                        ├── hpa-defaults
                        ├── wpa
                        └── monitoring
secrets → rds
```

### Network Architecture

The network account runs a connectivity stack per region:

```
vpc → transit-gateway → ram-share → tgw-route-tables → vpn-connection → route53-resolver
```

Workload accounts attach to the Transit Gateway via `tgw-attachment` in their platform stack.

---

## Repository Structure

```
platform-design/
├── terraform/modules/              # Terraform modules (143 modules)
│   ├── vpc/                        # VPC with deterministic CIDR allocation
│   ├── eks/                        # EKS cluster (terraform-aws-modules ~> 21.15)
│   ├── karpenter/                  # Karpenter controller (Helm)
│   ├── karpenter-nodepools/        # NodePool + EC2NodeClass CRDs
│   ├── keda/                       # KEDA event-driven autoscaler (Helm)
│   ├── hpa-defaults/               # Platform HPA (CoreDNS)
│   ├── wpa/                        # Datadog Watermark Pod Autoscaler
│   ├── rds/                        # RDS PostgreSQL
│   ├── secrets/                    # AWS Secrets Manager
│   ├── monitoring/                 # Monitoring infrastructure
│   ├── organization/               # AWS Organization + OUs
│   ├── scps/                       # Service Control Policies
│   ├── sso/                        # IAM Identity Center
│   ├── transit-gateway/            # Transit Gateway core
│   ├── tgw-attachment/             # TGW VPC attachments
│   ├── tgw-route-tables/           # TGW route tables
│   ├── ram-share/                  # AWS RAM resource sharing
│   ├── vpn-connection/             # Site-to-site VPN
│   ├── route53-resolver/           # DNS forwarding
│   └── ...
│
├── catalog/                        # Terragrunt catalog (reusable units & stacks)
│   ├── units/                      # 158 units
│   └── stacks/
│       ├── platform/               # Full platform stack
│       └── connectivity/           # Network connectivity stack
│
├── terragrunt/                     # Live infrastructure configuration
│   ├── root.hcl                    # Root config (S3 backend, providers)
│   ├── _org/                       # Management account (organization, SCPs, SSO, GuardDuty)
│   │   └── _global/
│   ├── network/                    # Network account (Transit Gateway, VPN)
│   │   └── {eu-west-1,...}/connectivity/
│   ├── dev/                        # Dev account
│   │   ├── account.hcl             # Env-specific vars + scaling profiles
│   │   └── {eu-west-1,...}/platform/
│   ├── staging/                    # Staging account
│   ├── prod/                       # Production account
│   └── dr/                         # Disaster recovery account
│
├── apps/                           # Application definitions (Helm values)
│   ├── chains/                     # Blockchain/chain services
│   ├── direct/                     # Direct routing services
│   ├── listeners/                  # Event listener services
│   ├── mono/                       # Monolithic services
│   ├── protocols/                  # Protocol services
│   └── infra/                      # Platform infrastructure apps
│       ├── aws-lb-controller/
│       ├── cert-manager/
│       ├── external-secrets/
│       ├── gatekeeper/
│       ├── kargo/
│       ├── velero/
│       └── observability/          # Grafana, Loki, Prometheus, Tempo, OTEL, Pyroscope
│
├── argocd/                         # ArgoCD GitOps configuration
│   ├── applicationset.yaml         # Workload ApplicationSet
│   ├── appproject-workloads.yaml   # AppProject definition
│   ├── kargo-bootstrap.yaml        # Kargo bootstrap
│   └── workloads/                  # Per-team workload configs
│
├── kargo/                          # Kargo progressive delivery
│   ├── analysis-templates/
│   ├── projects/
│   ├── stages/                     # Per-team stage definitions
│   └── warehouses/
│
├── helm/app/                       # Generic application Helm chart
│
├── ai-sre/                         # Python — Agentic SRE (agents, guardrails, MCP servers, memory, runbooks)
├── platform-contracts/             # Machine-readable JSON Schema (Draft 2020-12) product & delivery contracts
├── dns-monitor/                    # Go — DNS health monitoring daemon
├── failover-controller/            # Go — Failover orchestration with state machine
├── dns-sync/                       # DNS zone synchronization
├── services/                       # Reference services
│   ├── example-api/
│   └── hello-world/
│
├── k8s/                            # Kubernetes deployment manifests
│   ├── dns-monitor/
│   ├── dns-sync/
│   ├── failover-controller/
│   └── monitoring/                 # ServiceMonitor + PrometheusRules
│
├── kubernetes/                     # Kubernetes configurations
│   ├── deployments/                # x86/Graviton examples
│   ├── karpenter/                  # NodePool/provisioner configs
│   └── security/                   # RBAC and security policies
│
├── network-policies/               # K8s NetworkPolicy manifests
├── monitoring/dashboards/          # Grafana dashboard JSON
├── checkov-policies/               # Custom AWS Well-Architected checks
├── database/migrations/            # SQL schema migrations
├── envs/                           # Per-env Helm/Kustomize value overrides
├── scripts/                        # Deploy, validate, preflight, cleanup
├── tests/                          # Python E2E + integration tests
├── tools/dns-admin/                # DNS administration utility
│
├── .github/workflows/              # CI/CD, security, drift & policy pipelines (35 workflows)
├── docs/                           # Architecture docs, 57 ADRs (docs/adrs/), and diagrams (docs/diagrams/)
├── DEPLOYMENTS.md                  # Environment deployment inventory
└── CHANGELOG.md
```

---

## Technical Stack

| Category | Components |
|----------|-----------|
| **Cloud** | AWS (EKS, EC2, RDS, S3, Transit Gateway, RAM, SSO, GuardDuty, Organizations) |
| **Bare-metal** | Talos Linux, Cluster API, Ansible (firmware / NIC / kernel tuning), MinIO (Iceberg backing store) |
| **IaC** | Terraform >= 1.11, Terragrunt >= 0.68, AWS Provider ~> 6.0, Cluster API providers |
| **Kubernetes** | EKS 1.34 (AWS), Talos-managed k8s (UK), Karpenter, KEDA, Cilium CNI, Volcano gang scheduling, DRA |
| **GitOps** | ArgoCD (ApplicationSets), Kargo (progressive delivery, extended to edge rollouts) |
| **Observability** | Prometheus, Grafana, Loki, Tempo, OpenTelemetry, Pyroscope, DCGM (GPU); Kafka reverse-topic for edge telemetry |
| **Security** | OPA/Gatekeeper, External Secrets Operator, Cert-Manager, Velero, Network Policies, Cilium WireGuard, Cosign (OCI signing) |
| **Languages** | Go (controllers, edge binary), Python (training, tests), HCL (infrastructure), Bash (scripts), Rust (hot-path scoring components where applicable) |
| **Data** | Kafka (ingestion + back-channel), QuestDB (tick hot store), Apache Iceberg on MinIO (cold archive), DuckDB / Trino (batch template mining), PostgreSQL / RDS (state, registry, labels), Redis (edge feature cache), Qdrant (vector similarity) |
| **ML / Inference** | Qwen 2.5 3B base, LoRA adapters, vLLM (multi-LoRA serving), NVIDIA TensorRT-LLM (edge), Triton Inference Server (XGBoost/LightGBM via FIL), LiteLLM (gateway), Argilla (label / feedback UI), Airflow (training DAGs) |
| **CI/CD** | GitHub Actions (35 workflows), Terratest, Conftest/OPA, Checkov, tfsec, Infracost, Zizmor, Gitleaks, ShellCheck, kubeconform, Cosign |
| **DNS** | Cloudflare, Route53, custom failover controllers |

---

## CI/CD Pipelines

The repository runs **35 GitHub Actions workflows** covering IaC validation, policy-as-code, cost estimation, drift detection, supply-chain security, ML pipelines, and reusable delivery workflows. See [docs/ci-cd/README.md](docs/ci-cd/README.md) and the [CI/CD Pipeline Diagram](docs/diagrams/cicd-pipeline-diagram.png) for the full design.

| Category | Key Workflows / Checks |
|----------|------------------------|
| **Terraform & Terragrunt** | `terraform-validate`, `terragrunt-validate`, `terragrunt-plan`, `terragrunt-apply`, `terratest`, `drift-detection`, `infracost` |
| **Kubernetes & Helm** | `helm-validate`, `k8s-validate` (kubeconform), `yaml-lint` |
| **Policy & Security Gates** | `conftest-opa`, `well-architected` (Checkov), `terraform-compliance`, `tfsec`, `policy-access-check`, `secret-scan` (Gitleaks), `zizmor` |
| **Contracts & ML Pipelines** | `platform-contracts-validate`, `version-manifest-validate`, `ml-pipeline`, `ml-pipeline-aws`, `ml-pipeline-baremetal`, `ml-monitoring-baremetal-validate` |
| **Code & Reusable Delivery** | `go-ci` (`dns-monitor`, `failover-controller`), `shellcheck`, `container-build`, reusable SAST/dep-scan/ArgoCD deploy workflows |

---

## Environments

| Environment | AWS Account | Purpose | Karpenter Profile |
|-------------|------------|---------|-------------------|
| **_org** | Management | AWS Organization, SCPs, SSO, GuardDuty | N/A |
| **network** | Network | Transit Gateway, VPN, Route53 Resolver | N/A |
| **dev** | Non-Prod | Development workloads | Small pools, 80-90% spot, 30s consolidation |
| **staging** | Non-Prod | Pre-production validation | Medium pools, 70-85% spot, 60s consolidation |
| **prod** | Production | Production workloads | Large pools, 60-70% spot, 300s consolidation |
| **dr** | DR | Disaster recovery standby | Medium pools, 50% spot, 600s consolidation |

Each workload environment deploys to 4 EU regions: `eu-central-1`, `eu-west-1`, `eu-west-2`, `eu-west-3`.

---

## Getting Started

### Prerequisites

- AWS CLI configured with appropriate permissions
- Terraform >= 1.11.0
- Terragrunt >= 0.68.0
- kubectl
- Helm

### Bootstrap State Backends (one-time, per account)

Before any Terragrunt unit can run, every account needs an S3 bucket and
DynamoDB lock table for remote state. The bootstrap stack at
[`bootstrap/state-backend/`](bootstrap/state-backend/README.md) creates them.

```bash
# Authenticate to the management account, then:
./scripts/deploy-state-backends.sh plan              # plan all member accounts
./scripts/deploy-state-backends.sh apply             # apply all
./scripts/deploy-state-backends.sh plan dev          # single account
```

The script assumes `OrganizationAccountAccessRole` into each member account,
runs the bootstrap stack with **local state** (no chicken-and-egg), and
provisions:

- `tfstate-<account>-<region>` — versioned, encrypted, public-access blocked,
  TLS-only, with `prevent_destroy`
- `terraform-locks-<account>` — DynamoDB PAY_PER_REQUEST + PITR + SSE,
  `prevent_destroy`

These names are **load-bearing** — they match the `remote_state` block in
[`terragrunt/root.hcl`](terragrunt/root.hcl). After bootstrap, every
Terragrunt unit picks up the backend automatically.

See [`terraform/modules/state-backend/README.md`](terraform/modules/state-backend/README.md)
for module-level details and [`bootstrap/state-backend/README.md`](bootstrap/state-backend/README.md)
for the bootstrap workflow and rollback procedure.

### Deploy a Platform Stack

```bash
# Deploy dev environment in eu-west-1
cd terragrunt/dev/eu-west-1/platform
terragrunt stack plan
terragrunt stack apply
```

### Deploy Network Connectivity

```bash
# Deploy network account connectivity in eu-west-1
cd terragrunt/network/eu-west-1/connectivity
terragrunt stack plan
terragrunt stack apply
```

### Deploy Organization Resources

```bash
# Deploy AWS Organization, SCPs, SSO (global, run once)
cd terragrunt/_org/_global/organization
terragrunt apply

cd ../scps
terragrunt apply
```

### Connect to Cluster

```bash
aws eks update-kubeconfig --name <cluster-name> --region <region>
kubectl get nodes
```

---

## Documentation

| Document | Description |
|----------|------------|
| [**Architecture Decision Records (57 ADRs)**](docs/adrs/README.md) | **Full ADR index: OU split, Cilium, Pod Identity, Kyverno/Cosign, OTel SLO-gating, CI/CD supply chain** |
| [**Platform Contracts**](platform-contracts/README.md) | **Machine-readable schemas and SHA-256 indexed bundles for humans and agents** |
| [**CI/CD Architecture**](docs/ci-cd/README.md) | **Reusable workflows, supply-chain hardening, and deployment gates** |
| [**Architecture Diagrams**](docs/diagrams/overall.md) | **Overall topology, per-account diagrams, CI/CD, and AI-SRE architecture** |
| [**Deployment Inventory (DEPLOYMENTS.md)**](DEPLOYMENTS.md) | **Active environment and cluster deployment inventory** |
| [**Roadmap (PLAN.md)**](PLAN.md) · [ROADMAP.md](ROADMAP.md) | **Phased build plan and modernization roadmap** |
| [**Transaction analytics docs**](docs/transaction-analytics/) | **Architecture, data plane, ML, training, edge, UK DCs, compliance** |
| [Domains](docs/transaction-analytics/00-domains.md) | HFT, Solana, insurance exchange, RTB — data contracts and SLAs |
| [Three-tier architecture](docs/transaction-analytics/01-architecture.md) | Edge / UK bare-metal / AWS control plane |
| [Data plane](docs/transaction-analytics/02-data-plane.md) | Kafka, QuestDB, Iceberg, Redis, Postgres, Qdrant |
| [ML inference](docs/transaction-analytics/03-ml-inference.md) | Qwen 2.5 3B + LoRA, TRT-LLM, vLLM, Triton |
| [Training pipeline](docs/transaction-analytics/04-training-pipeline.md) | Labels, retraining triggers, LLM-as-judge |
| [Edge deployment](docs/transaction-analytics/05-edge-deployment.md) | OCI + raw binary, Kafka back-channel, signed rollouts |
| [UK data centres](docs/transaction-analytics/06-uk-datacenters.md) | Talos, Cluster API, Ansible, multi-tenancy, DR |
| [Compliance & security](docs/transaction-analytics/07-compliance-security.md) | SOC2 mapping, tenant isolation, PCI-DSS out of scope |
| [Platform Overview](docs/platform-overview.md) | High-level infra architecture |
| [Tech Stack](docs/01-tech-stack.md) | Technology decisions |
| [Terragrunt Strategy](docs/02-terragrunt-strategy.md) | Multi-env IaC approach |
| [Scale Patterns](docs/scale-patterns.md) | 1k-5k node scaling design |
| [Observability Architecture](docs/observability-architecture.md) | Monitoring/logging/tracing design |
| [GPU Inference Definition of Done](docs/gpu-inference-dod.md) | Acceptance criteria for GPU cluster |
| [SRE Runbook](docs/sre-runbook.md) | Operational procedures |
| [Runbooks](docs/runbooks/) | DNS failover, DR, sync failure procedures |
| [Terraform README](terraform/README.md) | Module documentation |
| [Terragrunt README](terragrunt/README.md) | Live config documentation |
| [CHANGELOG](CHANGELOG.md) | Version history |

---

## Scale Targets

| Metric | Target |
|--------|--------|
| Kubernetes Nodes | 1,000 - 5,000 |
| Pods | 100,000+ |
| Data Ingest | 100 Gbps+ |
| API Latency | <100ms P99 |
| Node Provisioning | <60 seconds |

---

## Author

Maintained by **Igor Gerasimov** — Principal Platform Engineer / Engineering Manager (Kraków, Poland · Remote EU/US).

- GitHub: [github.com/100rd](https://github.com/100rd)
- LinkedIn: [linkedin.com/in/gigor123](https://www.linkedin.com/in/gigor123/)
