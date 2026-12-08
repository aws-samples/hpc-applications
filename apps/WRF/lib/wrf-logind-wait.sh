#!/bin/bash
# =============================================================================
# WRF logind wait
# =============================================================================
# Sourced by the WRF benchmark scripts (x86/wrf-benchmark*.sbatch and
# Arm/wrf-benchmark.sbatch), which call it right before they start WRF, and
# exercised directly by tests/test-logind-wait.sh (needs neither Slurm nor WRF).
#
#   wrf_wait_logind   waits, at most 30 s, while systemd-logind closes this
#                     user's session, and prints how long it waited; with no
#                     such session it returns at once. LOGIND_WAITED is then
#                     the number of half seconds it waited.
#
# It returns 0 whether or not it waited, so a caller running under
# `set -euo pipefail` goes on.
# =============================================================================

# wrf_wait_logind
# Wait while systemd-logind closes this user's session. A job submitted with an
# sbatch --export list (any value but ALL or NIL, NONE included) starts with
# Slurm loading the user's login environment (su - <user>) on the job's first
# node. That opens and closes a systemd-logind session, and where logind removes
# a user's IPC objects once the user's last session has ended (RemoveIPC=yes,
# its default), it removes the user's files in /dev/shm about 10 seconds later
# (UserStopDelaySec), the shared memory MPI creates for the ranks on a node
# among them. So while logind is closing this user, the job waits, at most 30 s,
# before MPI starts: logind is done with the user right after that clean-up.
# With no such session (a job submitted without an --export list, a user with an
# open session or lingering), loginctl answers at once and nothing waits.
wrf_wait_logind() {
    LOGIND_WAITED=0
    if command -v loginctl >/dev/null 2>&1; then
        while [ "$(loginctl show-user "$(id -u)" -p State --value 2>/dev/null)" = closing ] && (( LOGIND_WAITED < 60 )); do
            sleep 0.5
            LOGIND_WAITED=$(( LOGIND_WAITED + 1 ))
        done
        if (( LOGIND_WAITED > 0 )); then
            echo "==> waited $(( LOGIND_WAITED / 2 )).$(( LOGIND_WAITED % 2 * 5 )) s while systemd-logind closed this user's session, before starting MPI"
        fi
    fi
}
