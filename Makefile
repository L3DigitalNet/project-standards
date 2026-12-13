# ── Handoff-target guard (#223, #263) ──
# `make handoff-validate` and `make handoff-drift-check` are read-only grants in
# .agents/command-guard-allow.txt. A handoff invocation must therefore run nothing but
# its own recipe: a co-invoked goal (`make handoff-validate go-tools`) or an injected
# prerequisite (`.EXTRA_PREREQS=go-tools`) would run a writer under a read-only grant —
# go-tools reaches the network, go-format rewrites files, githooks rewrites
# .git/hooks. The deployed command guard refuses make options, extra goals and every
# `NAME=value` word itself; this block is the second line of defence for any guard
# build or allow-file line that would admit more.
#
# ORDERING: this block must stay the first thing in the Makefile. GNU make expands a
# command-line `NAME=value` wherever the makefile first references NAME, and that
# expansion can run `$(eval undefine MAKECMDGOALS)`; any reference above this block
# (the original guard sat below `go-lint: $(GOLANGCI_LINT)`) disarms it.
#
# No check here expands a variable an invocation can set. Inputs are read through
# `origin` and `flavor`, which never expand, and the derived lists are `override`
# definitions, so `HANDOFF_TARGETS=` and the like are silently ignored:
#   - .VARIABLES must still be make's own: `X:=$(eval undefine .VARIABLES)` empties it
#     and would hide every variable from the walks below.
#   - A command-line variable of flavor `simple` (`X:=…`, `X::=…`) is refused for every
#     target. Make expands it while it is still reading its arguments and appending
#     goals to MAKECMDGOALS, so an embedded `$(eval undefine MAKECMDGOALS)` silently
#     drops the goals named before it (`make handoff-validate X:=… go-tools` leaves
#     MAKECMDGOALS = `go-tools`), and no later check can recover them.
#   - MAKECMDGOALS must have make's own origin (`default`, or `undefined` with no
#     goals), for every target. Make leaves it alone when the command line or the
#     environment already defines it, so any other origin hides the real goals, and
#     whether a handoff target is among them is then unknowable: failing closed is the
#     only safe answer. Nothing in this repository sets it.
#   - With a handoff goal, every command-line variable except SINCE is refused, which
#     closes `.EXTRA_PREREQS=`, `MAKEFILES=`, `SHELL=`, `.SHELLFLAGS=` and any future
#     special variable as a class; environment-origin special variables (`.`-names,
#     MAKEFILES, VPATH, GPATH) and `-e` overrides are refused too.
#   - SINCE's unexpanded text must hold no `$`: SINCE is exported, and make expands an
#     exported command-line value when it builds the recipe environment.
#
# RESIDUAL, stopped only by the external command guard (it refuses every option and
# every `NAME=value` word): make options (`--eval`, `-f`, `-E`, `-e`, `-j`, `-W`), and
# the two command-line operators that run code before any makefile line yet report
# flavor `recursive` — `X!=cmd` runs a shell, and `X:::=$(eval …)` can rewrite
# MAKECMDGOALS or inject target-specific variables while leaving only its expanded
# value behind. The `.EXTRA_PREREQS` pin on the handoff targets further down covers
# the injected-prerequisite half of that residual.
override HANDOFF_TARGETS := handoff-validate handoff-drift-check
ifneq ($(origin .VARIABLES),default)
$(error .VARIABLES was tampered with (origin: $(origin .VARIABLES)); the handoff-target guard cannot inspect variables)
endif
override HANDOFF_CMDLINE_VARS := $(strip $(foreach v,$(.VARIABLES),$(if $(findstring command line,$(origin $(v))),$(v))))
override HANDOFF_IMMEDIATE_VARS := $(strip $(foreach v,$(HANDOFF_CMDLINE_VARS),$(if $(filter simple,$(flavor $(v))),$(v))))
ifneq ($(HANDOFF_IMMEDIATE_VARS),)
$(error command-line variables must use NAME=value, not an immediate assignment that is expanded before the handoff-target guard runs; refusing: $(HANDOFF_IMMEDIATE_VARS))
endif
ifeq ($(filter default undefined,$(origin MAKECMDGOALS)),)
$(error MAKECMDGOALS must not be assigned (origin: $(origin MAKECMDGOALS)); it would hide co-invoked goals from the handoff-target guard)
endif
override HANDOFF_EXTRA_GOALS := $(filter-out $(HANDOFF_TARGETS),$(MAKECMDGOALS))
ifneq ($(filter $(HANDOFF_TARGETS),$(MAKECMDGOALS)),)
ifneq ($(HANDOFF_EXTRA_GOALS),)
$(error handoff targets must be invoked alone; refusing co-invoked goal(s): $(HANDOFF_EXTRA_GOALS))
endif
override HANDOFF_REFUSED_VARS := $(filter-out SINCE,$(HANDOFF_CMDLINE_VARS))
ifneq ($(HANDOFF_REFUSED_VARS),)
$(error handoff targets accept no command-line variable but SINCE; refusing: $(HANDOFF_REFUSED_VARS))
endif
override HANDOFF_ENV_REFUSED := $(strip \
	$(foreach v,$(filter .% MAKEFILES VPATH GPATH,$(.VARIABLES)),$(if $(filter environment,$(origin $(v))),$(v))) \
	$(foreach v,$(.VARIABLES),$(if $(findstring environment override,$(origin $(v))),$(v))))
ifneq ($(HANDOFF_ENV_REFUSED),)
$(error handoff targets refuse make special variables from the environment and -e overrides; refusing: $(HANDOFF_ENV_REFUSED))
endif
ifeq ($(origin SINCE),command line)
ifneq ($(findstring $$,$(value SINCE)),)
$(error SINCE must be a literal object id; refusing a value containing `$$`)
endif
endif
override .EXTRA_PREREQS :=
endif

GO_FILES := $(shell find . -type f -name '*.go' -not -path './vendor/*' -not -path './.tools/*')
# Package discovery runs inside each Go lane's recipe, not in a `$(shell ...)` at parse
# time: `$(shell)` discards the exit status, so a broken `go list` (bad GOFLAGS, an
# unparsable go.mod, a missing toolchain) printed nothing and every lane below took the
# "no packages" branch — vet, lint, tests, build, and govulncheck all skipped while the
# gate stayed green. Here a failed `go list` stops the lane, and only a `go list` that
# succeeds with empty output counts as a legitimate skip.
# Usage in a recipe: `@$(call go_packages_or_skip,<label>) <command>`.
go_packages_or_skip = packages="$$(go list ./...)" || { echo "error: 'go list ./...' failed; refusing to skip $(1) on a package-discovery error." >&2; exit 1; }; if [ -z "$$packages" ]; then echo "No Go packages yet; $(1) skipped."; exit 0; fi;
GOLANGCI_LINT := .tools/bin/golangci-lint
GOLANGCI_LINT_VERSION := v2.12.2

.PHONY: go-tools go-format go-format-check go-vet go-lint go-test go-build go-audit go-mod-check go-binary go-verify-binary go-verify-binary-stamped go-check handoff-validate handoff-drift-check githooks release-reconcile release-golden

# Installed with `go install` rather than the upstream install.sh: the module path and
# version go through Go's checksum database, so the bytes we execute are verified against
# a transparency log. Piping install.sh from a mutable Git tag to `sh` verified nothing —
# a retagged or compromised raw.githubusercontent response executed as root-capable shell.
# The trade-off is upstream's documented one: a `go install` build is slower and may lack
# embedded version metadata. Output path stays .tools/bin so go-lint and CI are unchanged.
go-tools:
	mkdir -p .tools/bin
	GOBIN=$(CURDIR)/.tools/bin go install github.com/golangci/golangci-lint/v2/cmd/golangci-lint@$(GOLANGCI_LINT_VERSION)

go-format:
	@if [ -n "$(GO_FILES)" ]; then gofmt -w $(GO_FILES); fi

go-format-check:
	@if [ -n "$(GO_FILES)" ]; then \
		files="$$(gofmt -l $(GO_FILES))"; \
		if [ -n "$$files" ]; then printf '%s\n' "$$files"; exit 1; fi; \
	fi

go-vet:
	@$(call go_packages_or_skip,vet) go vet ./...

go-lint: $(GOLANGCI_LINT)
	@$(call go_packages_or_skip,lint) $(GOLANGCI_LINT) run ./...

$(GOLANGCI_LINT):
	$(MAKE) go-tools

go-test:
	@$(call go_packages_or_skip,tests) go test -race -cover ./...

go-build:
	@$(call go_packages_or_skip,build) go build ./...

go-audit:
	@$(call go_packages_or_skip,vulnerability scan) go tool govulncheck ./...

go-mod-check:
	go mod tidy -diff
	go mod verify

# Payloads ship these binaries as committed bytes, so the source in this commit and the
# committed binaries must never diverge (spec NFR-005). The rebuild-compare runs here in
# the Go gate rather than in reconcile (plan decision D-004): consumers get bytes only,
# and this repository owns the proof that they match reviewed source.
#
# Every committed Go artifact belongs in both lists. A binary built but not verified
# would let the payload drift from its source with a green gate.
go-binary:
	scripts/build-gh-workflow.sh
	scripts/build-agent-handoff-session-start.sh
	scripts/build-command-provider-fixture.sh

go-verify-binary:
	scripts/build-gh-workflow.sh --verify
	scripts/build-agent-handoff-session-start.sh --verify
	scripts/build-command-provider-fixture.sh --verify

# What `go-check` actually depends on: the same proof, skipped when the content key in
# scripts/go-verify-stamp.sh says nothing it depends on has moved since it last passed
# (#227 E3 item 8 — three cold `go build` runs on every gate, almost always over
# unchanged bytes). `go-verify-binary` stays available as the unconditional target.
#
# Fail-closed by construction: only a clean `check` (exit 0) skips. A missing stamp, a
# stale stamp, and an indeterminate key (exit 2) all run the proof, so a fresh checkout,
# CI, and a newly synced remote workspace verify rather than trust. The stamp is written
# only after the proof passes, and never when it fails, so a red gate cannot license a
# skip on the next run.
#
# GO_VERIFY_FORCE=1 runs it regardless of the stamp — the release runbook's post-publish
# reproducibility proof (R11) must be an unconditional rebuild-and-compare, not a cache hit.
go-verify-binary-stamped:
	@if [ "$${GO_VERIFY_FORCE:-}" = "1" ]; then \
		echo "go-verify-binary: GO_VERIFY_FORCE=1 — running the reproducibility proof unconditionally"; \
		$(MAKE) --no-print-directory go-verify-binary && scripts/go-verify-stamp.sh write; \
	elif scripts/go-verify-stamp.sh check; then \
		echo "go-verify-binary: skipped — Go source, build scripts, and committed artifacts are unchanged since the last passing proof (GO_VERIFY_FORCE=1 to force)"; \
	else \
		$(MAKE) --no-print-directory go-verify-binary && scripts/go-verify-stamp.sh write; \
	fi

go-check: go-format-check go-mod-check go-vet go-lint go-test go-build go-audit go-verify-binary-stamped

# SINCE reaches the recipe through the environment and is never interpolated into the
# command line, so a value like `abc;id` cannot become a second shell command; the hex
# check below then rejects anything that is not a plausible Git OID before `uv run` sees
# it. Both halves are deliberate: the export removes the injection, the check keeps a
# typo from reaching the CLI as a silent no-op argument. Bounds are Git's own abbreviated
# (7) and full SHA-1 (40) lengths. The check is a whole-string `case`, not `grep`: grep
# matches per line, so `abc1234<newline>anything` would pass on its first line.
export SINCE

# A target-specific `override` outranks any earlier target-specific definition, including
# one an `X:::=$(eval …)` value injected before the guard ran (see the guard header).
$(HANDOFF_TARGETS): override .EXTRA_PREREQS :=

# The installed skill's agent-handoff CLI commands cannot resolve the catalog
# projection from the source checkout (exits 3, "installed catalog projection
# is unavailable") without the extracted candidate wheel on PYTHONPATH — see
# README "Developing this repository". These targets wrap that requirement so
# a fresh session doesn't have to rediscover it.
handoff-validate:
	@if [ -n "$${SINCE:-}" ]; then \
		case "$${SINCE}" in *[!0-9a-fA-F]*) since_ok=no ;; *) since_ok=yes ;; esac; \
		if [ "$${since_ok}" != yes ] || [ "$${#SINCE}" -lt 7 ] || [ "$${#SINCE}" -gt 40 ]; then \
			echo "SINCE must be a 7-40 character hex object id; refusing: $${SINCE}" >&2; exit 2; \
		fi; \
	fi
	@test -d build/wheel-runtime || { echo "build/wheel-runtime missing: see README 'Developing this repository'"; exit 1; }
	PYTHONPATH=$(CURDIR)/build/wheel-runtime uv run project-standards agent-handoff validate --repo . $${SINCE:+--since "$${SINCE}"}

handoff-drift-check:
	@test -d build/wheel-runtime || { echo "build/wheel-runtime missing: see README 'Developing this repository'"; exit 1; }
	PYTHONPATH=$(CURDIR)/build/wheel-runtime uv run project-standards agent-handoff drift-check --repo .

# Release-train steps R4 and R5 from the release runbook, which was their only
# sequencer (#227 E3 item 7). Both are release-time mutations of the dogfooded control
# plane and the synthetic golden fixture; nothing else invokes them.
#
# RELEASE reaches the recipe through the environment and is never interpolated into the
# command line — the same rule as SINCE above, for the same reason — and the semver check
# below rejects anything that is not a canonical X.Y.Z before `uv run` sees it.
export RELEASE

# Two `reconcile --apply` passes are required by design, not defensive repetition: when
# the installed catalog is stale, pass 1 plans only the catalog refresh and pass 2 moves
# the packages (lesson 2026-08-26-reconcile-cp-verify-hides-missing-locked-target). Pass 2
# must report no mutations; if it does not, stop and diagnose rather than running a third.
#
# The closing grep is the observable: both files must read the new release. When reconcile
# instead refuses with PC-RELEASE-PAYLOAD-MUTATED, PC-CATALOG-DIGEST-REPLACED,
# CP-CONTROL-STATE, or CP-MODIFIED-MANAGED, the cause is usually a `.standards/catalog.toml`
# rendered mid-train, not a payload defect; the runbook's three-step restore is the recovery
# and is deliberately not automated here, because each step is a judgment call.
release-reconcile:
	@test -d build/wheel-runtime || { echo "build/wheel-runtime missing: see README 'Developing this repository'"; exit 1; }
	PYTHONPATH=$(CURDIR)/build/wheel-runtime uv run project-standards reconcile --apply
	PYTHONPATH=$(CURDIR)/build/wheel-runtime uv run project-standards reconcile --apply
	PYTHONPATH=$(CURDIR)/build/wheel-runtime uv run project-standards validate
	grep -n '^release' .standards/catalog.toml .standards/lock.toml

# `--output` is resolved relative to `--root`, not to the working directory
# (`_resolved_output`, src/project_standards/package_contract/cli.py, which refuses any
# path escaping the root). Passing the repo-relative path is the recurring trap: it either
# fails or, worse in an earlier form, renders the REAL repository catalog over the
# synthetic fixture. That is why `expected/catalog.toml` is spelled relative here.
#
# The diff is the proof the render came from the synthetic fixture: exactly two lines move,
# `release` and the derived `digest`. Any package stanza moving means `--root` was wrong.
release-golden:
	@printf '%s' "$${RELEASE:-}" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$$' || { echo "release-golden requires RELEASE=X.Y.Z" >&2; exit 2; }
	@test -d build/wheel-runtime || { echo "build/wheel-runtime missing: see README 'Developing this repository'"; exit 1; }
	PYTHONPATH=$(CURDIR)/build/wheel-runtime uv run project-standards standards render-consumer-catalog --root tests/fixtures/package_contract/valid/full --catalog-major "$${RELEASE%%.*}" --output expected/catalog.toml --tool-release "$${RELEASE}"
	git diff -- tests/fixtures/package_contract/valid/full/expected/catalog.toml

# The tracked `main` commit guard, installed into the common .git/hooks. Also run
# by scripts/bootstrap-worktree.sh; this target exists for a checkout that was
# never bootstrapped. Deliberately not a scripts/verify.sh dependency: a gate that
# rewrites the developer's hooks as a side effect of running tests is a surprise,
# and verify.sh must stay runnable on the rexec worker, which has no hooks to own.
githooks:
	scripts/install-githooks.sh
