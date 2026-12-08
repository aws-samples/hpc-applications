#!/bin/bash
# =============================================================================
# Tests for lib/wrf-logind-wait.sh, with stub loginctl and sleep commands
# =============================================================================
# Needs no Slurm, no EC2, no WRF, no MPI, no systemd-logind and no AWS
# credentials.
#
#   ./tests/test-logind-wait.sh
#
# The stub loginctl answers `show-user <uid> -p State --value` as STUB_LOGIND
# says: closing:<n> (closing for its first n calls, then exit 1, as once logind
# has freed the user), active, or none (exit 1, a user logind does not know).
# The stub sleep returns at once.
# =============================================================================
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LIB="${HERE}/../lib/wrf-logind-wait.sh"

pass=0; fail=0
ok()  { printf '  \033[32mPASS\033[0m %s\n' "$1"; pass=$((pass+1)); }
bad() { printf '  \033[31mFAIL\033[0m %s\n       expected: %s\n       actual:   %s\n' "$1" "$2" "$3"; fail=$((fail+1)); }
is()  { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1" "$3" "$2"; fi; }

if [ ! -r "${LIB}" ]; then
    bad "the helper library exists" "${LIB}" "missing"
    printf 'logind-wait tests: %d passed, %d failed\n' "${pass}" "${fail}"
    exit 1
fi

WORK="$(mktemp -d)"
trap 'rm -rf "${WORK}"' EXIT

mkdir -p "${WORK}/stubs" "${WORK}/nologinctl"
cat > "${WORK}/stubs/loginctl" <<'EOF'
#!/bin/bash
printf '%s\n' "$*" >> "${STUB_STATE}/loginctl.log"
calls=$(wc -l < "${STUB_STATE}/loginctl.log")
case "${STUB_LOGIND:-none}" in
    active) echo active; exit 0 ;;
    closing:*) [ "${calls}" -le "${STUB_LOGIND#closing:}" ] && { echo closing; exit 0; }; exit 1 ;;
    *) exit 1 ;;
esac
EOF
cat > "${WORK}/stubs/sleep" <<'EOF'
#!/bin/bash
printf '%s\n' "$*" >> "${STUB_STATE}/sleep.log"
EOF
cp "${WORK}/stubs/sleep" "${WORK}/nologinctl/sleep"
chmod +x "${WORK}/stubs/loginctl" "${WORK}/stubs/sleep" "${WORK}/nologinctl/sleep"

# The host's tools the lib and the stubs need, and no loginctl or sleep of the host.
mkdir -p "${WORK}/host"
for t in bash env id wc cat; do ln -s "$(command -v "${t}")" "${WORK}/host/${t}"; done

# run <bin dir> <STUB_LOGIND>: source the lib and call wrf_wait_logind in a clean
# shell with that bin dir first on the PATH; sets OUT, RC, CALLS and SLEEPS.
run() {
    local state="${WORK}/state.$$.${RANDOM}"
    mkdir -p "${state}"
    OUT="$(env -i PATH="$1:${WORK}/host" STUB_STATE="${state}" STUB_LOGIND="$2" \
        bash --noprofile --norc -c 'set -euo pipefail; . "$1"; wrf_wait_logind; echo "waited=${LOGIND_WAITED}"' \
        _ "${LIB}" 2>&1)"
    RC=$?
    CALLS="$(cat "${state}/loginctl.log" 2>/dev/null | wc -l)"
    SLEEPS="$(cat "${state}/sleep.log" 2>/dev/null | wc -l)"
}

LINE="==> waited 1.5 s while systemd-logind closed this user's session, before starting MPI"

echo "== while logind is closing the session =="
run "${WORK}/stubs" closing:3
is "closing for 3 answers: exit status" "${RC}" "0"
is "closing for 3 answers: 4 loginctl calls, 3 sleeps" "${CALLS}/${SLEEPS}" "4/3"
is "closing for 3 answers: the waited line" "${OUT}" "${LINE}
waited=3"
run "${WORK}/stubs" closing:1000
is "closing past 30 s: 60 sleeps, then it goes on" "${RC}/${SLEEPS}" "0/60"
is "closing past 30 s: the waited line" "${OUT}" "==> waited 30.0 s while systemd-logind closed this user's session, before starting MPI
waited=60"

echo "== with no closing session =="
for state in none active; do
    run "${WORK}/stubs" "${state}"
    is "${state}: one loginctl call, no sleep, nothing printed" "${RC}/${CALLS}/${SLEEPS}/${OUT}" "0/1/0/waited=0"
done

echo "== with no loginctl =="
run "${WORK}/nologinctl" closing:3
is "no loginctl: no sleep, nothing printed" "${RC}/${SLEEPS}/${OUT}" "0/0/waited=0"

echo
printf 'logind-wait tests: %d passed, %d failed\n' "${pass}" "${fail}"
[ "${fail}" -eq 0 ] || exit 1
