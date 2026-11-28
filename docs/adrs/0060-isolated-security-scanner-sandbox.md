# ADR-0060: Run third-party security scanners in an isolated sandbox behind a findings contract

- Status: **Proposed**
- Date: 2026-11-28
- Authors: platform-team
- Related issues: Barbarossa security-testing integration
- Supersedes: (none)
- Superseded by: (none)

## Context

The platform wants to reuse community-maintained security testing tools (including
LLM-driven scanners) against its own preview and staging environments, instead of
re-implementing them. Such tools are untrusted code by default: they are young, change
quickly, are able to generate active network traffic, and may send collected context to an
external LLM provider. Their own configuration (target lists, rate limits, "safe mode") cannot
be the control that keeps them in scope, because a bug, a malicious update, or a prompt
injection from a scanned service can change their behaviour at runtime.

The consumers of the results (Barbarossa, CI gates, ticketing) also need one stable format
regardless of which tool produced a finding, so tools can be added or replaced without
touching the gate logic.

## Decision

1. Every scanner runs as a Kubernetes Job in the dedicated `security-sandbox` namespace on a
   tainted, dedicated node pool in a **non-production** cluster. Production clusters and
   production accounts are never a run location and never a target.
2. Scope is enforced **outside the tool**. A run is admitted only with a signed-off
   `ScanRun` manifest (`security-sandbox/contracts/scan-run.schema.json`). The runner renders
   the manifest's target list into a per-run `CiliumNetworkPolicy`; everything else is
   denied, including the instance metadata endpoint, the kube-apiserver, and other
   namespaces. The tool's own target configuration is advisory.
3. The pod has no Kubernetes API identity (no token automount, no RBAC), no cloud identity
   (no Pod Identity association, IMDS blocked), runs under Pod Security `restricted`, a
   read-only root filesystem, all capabilities dropped, and the gVisor `RuntimeClass` when
   available. Target credentials, if a run needs authenticated testing, are short-lived,
   scoped to the target realm, and minted per run.
4. LLM traffic, if the tool needs it, goes only through the platform LLM gateway (LiteLLM),
   which logs prompts and responses and pins the approved provider. Direct egress to LLM
   providers is denied.
5. Images are built from a pinned upstream commit, mirrored to the platform registry, and
   admitted only by digest. An upstream update is a pull request that bumps the commit and
   is reviewed as a diff.
6. Every run is bounded (`activeDeadlineSeconds`, `ResourceQuota`) and can be stopped
   immediately by applying the cluster-wide kill-switch policy, which denies all egress from
   the namespace without needing to find individual pods.
7. Tools never write to consumers directly. A per-tool adapter converts native output into
   `SecurityFinding` documents (`security-sandbox/contracts/finding.schema.json`). Raw
   evidence is stored in a restricted, Object-Locked bucket and referenced by URI and
   SHA-256, never inlined in findings.
8. Consumers (CI gate, Barbarossa, ticketing) read only validated findings. The default gate
   blocks on new `critical` or `high` findings with `confirmed` or `likely` confidence.
   `accepted-risk` requires an owner and an expiry.

## Consequences

- Positive: any tool can be swapped behind the same contract; a misbehaving or compromised
  tool cannot reach out-of-scope systems, cloud credentials, or the cluster API; every run is
  attributable to a human approval and an exact tool revision.
- Negative: authenticated and multi-hop testing needs explicit per-run credential plumbing;
  FQDN-based egress depends on Cilium DNS proxy; gVisor may break tools that need raw
  sockets (such runs fall back to `runc` only with an explicit manifest flag).
- Follow-ups: implement the runner that renders `ScanRun` into Job + policy; write the first
  tool adapter; wire the gate into Barbarossa CI.
