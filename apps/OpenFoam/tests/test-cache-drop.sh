#!/bin/bash
# =============================================================================
# The cache drop and THP step (../README.md, "Benchmark"), each benchmark script
# run end to end with the stubs of stubs.sh, as a 2-node job of 8 tasks. Here
# mpirun and srun run that step once per task they start, and sudo answers as
# it does without a rule that lets the user run tee without a password, or
# with one. What it pins:
#   * the step starts one task per node: mpirun -np 2, or srun --ntasks=2
#     --ntasks-per-node=1 (without --ntasks, srun in a batch job takes the
#     job's SLURM_NTASKS, one task per rank);
#   * every sudo call has -n, so sudo never waits for a password;
#   * without passwordless sudo, the run goes on: simpleFoam runs, the run is
#     recorded, and one NOTE says that the step was not done;
#   * with passwordless sudo, each node gets both settings, and no NOTE.
# Nothing is written on this host: sudo's stand-in reads tee's input and runs
# nothing, and sync's does nothing.
#
#   apps/OpenFoam/tests/test-cache-drop.sh
# =============================================================================
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=stubs.sh
source "${HERE}/stubs.sh"

NOTE="NOTE: could not drop the page cache or enable transparent huge pages (this needs passwordless sudo); the run goes on without them."

# sudo: logs each call (job, arguments) to sudo.log. With STUB_SUDO=refuse it
# answers as sudo does for a user with no rule for the command, in a job with no
# terminal; otherwise it reads tee's input, writes nothing and exits 0.
cat > "${STUBS}/bin/sudo" <<EOF
#!/bin/bash
printf '%s\t%s\n' "\${SLURM_JOB_ID:-}" "\$*" >> "${STUBS}/sudo.log"
if [ "\${STUB_SUDO:-allow}" = refuse ]; then echo "sudo: a password is required" >&2; exit 1; fi
case " \$* " in *" tee "*) cat > /dev/null ;; esac
exit 0
EOF
printf '#!/bin/bash\nexit 0\n' > "${STUBS}/bin/sync"
# mpirun and srun: a "bash -c <command>" launch, the step, runs <command> once
# per task (-np, -n or --ntasks of them, else SLURM_NTASKS, as srun takes it in
# a batch job), and fails if one of them fails; each such launch is logged (job,
# launcher, tasks, arguments) to prep.log. Every other launch goes to the stub
# of stubs.sh.
mv "${STUBS}/bin/mpirun" "${STUBS}/bin/mpirun.stub"
mv "${STUBS}/bin/srun" "${STUBS}/bin/srun.stub"
for launcher in mpirun srun; do
    cat > "${STUBS}/bin/${launcher}" <<EOF
#!/bin/bash
args=("\$@"); tasks=""; cmd=""
for ((i = 0; i < \${#args[@]}; i++)); do
  case "\${args[i]}" in
    -np|-n|--ntasks) tasks="\${args[i+1]:-}" ;;
    --ntasks=*) tasks="\${args[i]#--ntasks=}" ;;
    bash|/bin/bash) if [ "\${args[i+1]:-}" = -c ]; then cmd="\${args[i+2]:-}"; break; fi ;;
  esac
done
[ -n "\${cmd}" ] || exec "${STUBS}/bin/${launcher}.stub" "\$@"
tasks="\${tasks:-\${SLURM_NTASKS:-1}}"
printf '%s\t%s\t%s\t%s\n' "\${SLURM_JOB_ID:-}" "${launcher}" "\${tasks}" "\$*" >> "${STUBS}/prep.log"
rc=0
for ((t = 0; t < tasks; t++)); do bash -c "\${cmd}" || rc=1; done
exit "\${rc}"
EOF
done
chmod +x "${STUBS}"/bin/*
touch "${STUBS}/sudo.log" "${STUBS}/prep.log"

# prep_launches <job>: "<launcher> <tasks>" for each launch of the step, joined with |
prep_launches() { awk -F'\t' -v j="$1" '$1 == j {printf "%s%s %s", (n++ ? "|" : ""), $2, $3}' "${STUBS}/prep.log"; }
# prep_args <job>: the arguments of the job's last launch of the step
prep_args() { awk -F'\t' -v j="$1" '$1 == j {v = $4} END {print v}' "${STUBS}/prep.log"; }
# sudo_calls <job>: the job's sudo calls, "<count> <arguments>" for each, joined with |
sudo_calls() {
    awk -F'\t' -v j="$1" '$1 == j {print $2}' "${STUBS}/sudo.log" | sort | uniq -c \
        | awk '{c = $1; $1 = ""; printf "%s%s%s", (n++ ? "|" : ""), c, $0}'
}
notes() { grep -cxF -- "${NOTE}" <<<"${OUT}"; }

DROP="-n tee /proc/sys/vm/drop_caches"
THP="-n tee /sys/kernel/mm/transparent_hugepage/enabled"
job=700
for s in "${SCRIPTS[@]}"; do
    echo "== ${s} =="
    if skip_arm_here "${s}"; then
        skipt "${s}" "this host has a module system, which the Arm launcher loads, and which could put a real MPI first in PATH"
        continue
    fi
    case "${s}" in *intelmpi*) launcher=srun;; *) launcher=mpirun;; esac

    job=$((job + 1)); run_script "${s}" "${job}" SLURM_NTASKS=8 STUB_SUDO=refuse
    completes "without passwordless sudo" "${job}"
    check "without passwordless sudo: simpleFoam runs" 1 "$(launches "${job}" simpleFoam)"
    check "without passwordless sudo: recorded once" 1 "$(recorder_calls "${job}")"
    check "without passwordless sudo: one NOTE" 1 "$(notes)"
    check "without passwordless sudo: the step starts one task per node" "${launcher} 2" "$(prep_launches "${job}")"
    check "without passwordless sudo: sudo -n, refused once on each node" "2 ${DROP}" "$(sudo_calls "${job}")"

    job=$((job + 1)); run_script "${s}" "${job}" SLURM_NTASKS=8
    completes "with passwordless sudo" "${job}"
    check "with passwordless sudo: recorded once" 1 "$(recorder_calls "${job}")"
    check "with passwordless sudo: no NOTE" 0 "$(notes)"
    check "with passwordless sudo: the step starts one task per node" "${launcher} 2" "$(prep_launches "${job}")"
    check "with passwordless sudo: sudo -n writes both settings on each node" "2 ${DROP}|2 ${THP}" "$(sudo_calls "${job}")"
    if [ "${launcher}" = srun ]; then
        case " $(prep_args "${job}") " in
            *" --ntasks=2 --ntasks-per-node=1 "*) ok "srun is given --ntasks=2 --ntasks-per-node=1" ;;
            *) bad "srun is given --ntasks=2 --ntasks-per-node=1" "--ntasks=2 --ntasks-per-node=1" "$(prep_args "${job}")" ;;
        esac
    fi
done

finish "cache drop"
