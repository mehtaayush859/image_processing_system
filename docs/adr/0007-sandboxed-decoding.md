# ADR-0007: Decode and transform untrusted images in a sandboxed child process

Status: Proposed (Gate 5) · Date: 2026-12-05

## Context
The audit showed the transform-bomb DoS. Pillow has had about 50 advisories fixed in 13.0.0, so parser bugs must be contained.

## Decision
Pre-validation happens in the parent: byte limit, magic bytes, header pixel count, and a simulated op chain that computes output size. Execution happens in a spawned child (`multiprocessing` spawn context) with `setrlimit` (CPU, address space) on Linux, a wall-clock timeout with kill, and no network or filesystem paths passed (bytes in, bytes out). The container adds cgroup memory and CPU limits.

## Alternatives considered
In-process with limits only (a parser crash or hang takes down the server). seccomp, nsjail or gVisor (stronger, but Linux-only and complex, so post-MVP). A WASM build of the decoder (immature in Python).

## Consequences
About 20–50 ms of spawn overhead, which a warm worker pool will measure and mitigate. `RLIMIT_AS` is not reliably enforced on macOS (UNVERIFIED), so the security tests that depend on rlimits run in Linux CI.
