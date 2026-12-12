# Working with many coding agents: stub

STUB. Outline. The measurement rules are in [testing.md](testing.md); the repository rules in
[../../AGENTS.md](../../AGENTS.md) and [../agents/README.md](../agents/README.md).

## Outline

1. Research note first, then an implementation agent with a short brief: goal, the settled rows that apply, pointers,
   deliverable.
2. Model choice by task: design with no precedent, implementation of a clear design, log reading.
3. One report per agent; long jobs described (process, log, what to do when it ends), not waited on.
4. Locks with an owner and a reason for every shared resource (the GPU slot, a build tree, a remote machine).
5. Denied commands end that path: no routing around a permission decision.
6. Incidents that produced rules: self-matching wait loops, editing a running script, a dry flag that was not dry,
   deletions after a partial reference check, a disk filled by unowned leftovers.
