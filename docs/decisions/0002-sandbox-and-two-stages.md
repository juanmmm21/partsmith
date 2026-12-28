# 0002. A sandbox, and two processes that do not trust each other

## Context

CadQuery parts are Python programs, and here a language model writes them after reading text from a stranger. Filtering the source does not work in Python: there is always another way to reach `os`. The page may also be opened to other people one day, and adding isolation afterwards would mean reviewing everything.

## Decision

Scripts run under bubblewrap, from the first version:

- no network, no home folder, no environment variables, an empty temporary folder and an unprivileged user;
- a seccomp filter that allows threads, which the CAD kernel needs, and denies new processes;
- limits on processor time, wall time, memory and output size.

The work is split into two runs. **Build** executes the script and hands over a solid and what the script expects. **Inspect** starts clean, without the script, and measures the solid. A script that lies can only produce a bad part, not a good report about it.

If bubblewrap is missing or the system does not allow it, scripts are refused. There is no "run it anyway" option. The ready-made parts ship with the package and are trusted, so they still work.

## Alternatives

- **Containers.** They need a daemon and an image, which is a lot to ask of someone who wants a bracket.
- **WebAssembly.** A stronger wall, but the CAD kernel is a large native library, and this would tie the project to a separate and much less used build of it.
- **A virtual machine per part.** Stronger, slower to start, and it needs `/dev/kvm`.

## Consequences

Linux only. The kernel is shared, so a kernel bug is a way out. Opening the page to strangers needs more than this: accounts, quotas and a queue.
