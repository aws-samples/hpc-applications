"""Run the Active Directory template's domain admin node user data with stubs, for the stub tests.

ParallelCluster/CloudFormation/HPC-ActiveDirectory.yaml gives the domain admin node (AdDomainAdminNode) a bash script
as its user data. `render()` gives that script as CloudFormation renders it, with synthetic names and ARNs. `run(node,
work, tools)` runs it with bash -e, as the node does (its first line is #!/bin/bash -e), on a `Node`: the directory's
users and the two certificate secrets' version labels before the run. It returns what the script did (`Result`).

- The script runs from a copy that differs from it in the paths it uses outside its working directory alone (checked):
  /var/log/user-data.log, /dev/console, /etc/resolv.conf and /etc/sysconfig/network-scripts/ifcfg-eth0 name files of
  the run, and /opt/aws/bin/cfn-init and /opt/aws/bin/cfn-signal name stubs.
- The stubs: yum, cfn-init, chattr, logger and sleep do nothing, and sudo runs its command. cfn-signal notes the exit
  code it signals. realm and adcli read the admin password on their standard input and note only whether it is the
  right one; realm also refuses it on a node whose directory refuses the password (`Node.join_refused`), and adcli
  refuses to create a user that exists, as adcli does. adcli info names one domain controller of two, dc1, and adcli
  create-user creates the user disabled (userAccountControl 514, as adcli does) on the domain controller that
  --domain-controller names, or else on the other one, dc2. kinit reads the admin password on its standard input and
  stores a synthetic ticket in the file that KRB5CCNAME names, and kdestroy removes it. ldapsearch and ldapmodify take
  a Kerberos (GSSAPI) bind only, with that ticket and LDAPSASL_NOCANON=on, and refuse any other option: ldapsearch
  answers a user's DN and userAccountControl from the domain controller that -H names, and ldapmodify replaces that
  userAccountControl. openssl writes a synthetic key and certificate. aws answers the secretsmanager calls the script
  makes (get-secret-value, describe-secret and put-secret-value) with the permissions the template gives the node's
  role (JoinRole's inline policies; its two managed policies, AmazonSSMManagedInstanceCore and
  AmazonSSMDirectoryServiceAccess, allow no secretsmanager action), refuses any other call, and evaluates --query with
  jmespath, the library the AWS CLI uses, for its text output.
- The PATH holds no other aws, realm, adcli, kinit, kdestroy, ldapsearch, ldapmodify, openssl, yum, sudo, chattr,
  logger or sleep.

Each run makes the admin password and the synthetic private key at random, and keeps them in files of the run that only
the stubs read. No stub prints either, and the tests compare them with the script's output through checks that never
print a value.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import jmespath  # noqa: F401  The aws stub evaluates --query with it: without it, the tests stop here.

import cfn_template as cfn

TEMPLATE_PATH = cfn.REPO / "ParallelCluster" / "CloudFormation" / "HPC-ActiveDirectory.yaml"
TEMPLATE = cfn.load(TEMPLATE_PATH)
BASH = shutil.which("bash")

REGION = "us-east-2"
DOMAIN = "corp.example.com"
ARNS = {name: f"arn:aws:secretsmanager:{REGION}:111122223333:secret:synthetic-{name}"
        for name in ("AdminPasswordSecret", "DomainCertificateSecret", "DomainPrivateKeySecret")}
VALUES = {"AWS::StackName": "synthetic-ad", "AWS::Region": REGION, "Prep.DomainName": DOMAIN,
          "Prep.DnsIpAddress1": "10.0.0.10", "Prep.DnsIpAddress2": "10.0.1.10", **ARNS}

# Each path the script uses outside its working directory, the file or stub of the run that stands for it, and how many
# times the script names it.
MOVED = {
    "/opt/aws/bin/cfn-init": ("stubs/cfn-init", 1),
    "/opt/aws/bin/cfn-signal": ("stubs/cfn-signal", 1),
    "/var/log/user-data.log": ("state/user-data.log", 1),
    "/dev/console": ("state/console.log", 1),
    "/etc/resolv.conf": ("state/resolv.conf", 2),
    "/etc/sysconfig/network-scripts/ifcfg-eth0": ("state/ifcfg-eth0", 1),
}
HIDDEN = frozenset({"aws", "aws_completer", "realm", "adcli", "openssl", "yum", "sudo", "chattr", "logger", "sleep",
                    "cfn-init", "cfn-signal", "kinit", "kdestroy", "ldapsearch", "ldapmodify"})
PRINCIPAL = "Admin@" + DOMAIN.upper()
BASE = ",".join("DC=" + part for part in DOMAIN.split("."))
DOMAIN_CONTROLLERS = ("dc1." + DOMAIN, "dc2." + DOMAIN)  # adcli info names the first

STUBS = {
    "yum": '#!/bin/bash\necho "yum $1" >> "$NODE_STATE/calls"\n',
    "cfn-init": '#!/bin/bash\necho "cfn-init" >> "$NODE_STATE/calls"\n',
    "chattr": '#!/bin/bash\necho "chattr $1" >> "$NODE_STATE/calls"\n',
    "logger": "#!/bin/bash\ncat > /dev/null\n",
    "sleep": "#!/bin/bash\nexit 0\n",
    "sudo": '#!/bin/bash\nexec "$@"\n',
    "cfn-signal": r"""#!/bin/bash
# cfn-signal -e <code> --stack <stack> --resource <resource> --region <region>
[ "$1" = -e ] || exit 2
code=$2 resource=
while [ $# -gt 0 ]; do [ "$1" = --resource ] && resource=$2; shift; done
echo "cfn-signal $code $resource" >> "$NODE_STATE/calls"
echo "$code" > "$NODE_STATE/signal"
""",
    "realm": r"""#!/bin/bash
# realm join -U Admin <domain>, with the admin password on standard input. With the file join-refused in the state
# directory, the directory refuses the password, as it refuses one its password policy has expired.
IFS= read -r given || true
if [ "$1 $2 $3" = "join -U Admin" ] && [ "$given" = "$(cat "$NODE_STATE/admin-password")" ] \
        && [ ! -e "$NODE_STATE/join-refused" ]; then
    echo "realm join $4" >> "$NODE_STATE/calls"
    exit 0
fi
echo "realm refused" >> "$NODE_STATE/calls"
echo "realm: Couldn't join realm: the password was refused" >&2
exit 1
""",
    "adcli": r"""#!/bin/bash
# adcli info <domain> names the domain controller that discovery finds, dc1 (none with the file no-domain-controller
# in the state directory). adcli create-user -x -U Admin --domain=<domain> [--domain-controller=<dc>]
# --display-name=<name> <name>, the admin password on standard input, creates the user disabled, as adcli does
# (userAccountControl 514), on the domain controller named, or else on dc2.
if [ "$1" = info ]; then
    echo "adcli info $2" >> "$NODE_STATE/calls"
    echo "[domain]"
    echo "domain-name = $2"
    [ -e "$NODE_STATE/no-domain-controller" ] || echo "domain-controller = dc1.$2"
    echo "domain-controller-site = Default-First-Site-Name"
    echo "domain-controller-usable = yes"
    [ -e "$NODE_STATE/no-domain-controller" ] || echo "domain-controllers = dc1.$2 dc2.$2"
    echo "[computer]"
    exit 0
fi
IFS= read -r given || true
user=${@: -1}
if [ "$1 $2 $3 $4" != "create-user -x -U Admin" ] || [ "$given" != "$(cat "$NODE_STATE/admin-password")" ]; then
    echo "adcli refused" >> "$NODE_STATE/calls"
    exit 1
fi
if grep -qxF -- "$user" "$NODE_STATE/users"; then
    echo "adcli create-user $user: exists" >> "$NODE_STATE/calls"
    echo "adcli: creating user $user in domain failed: The user entry $user already exists in the domain" >&2
    exit 2
fi
dc=@SECOND_DC@
for arg in "$@"; do
    case $arg in --domain-controller=*) dc=${arg#--domain-controller=} ;; esac
done
echo "$user" >> "$NODE_STATE/users"
echo "$dc 514" > "$NODE_STATE/account-$user"
echo "adcli create-user $user" >> "$NODE_STATE/calls"
""",
    "kinit": r"""#!/bin/bash
# kinit <principal>, the password on standard input: it stores a synthetic ticket in the file that KRB5CCNAME names,
# under TMPDIR, as mktemp makes it. With the file kerberos-refused in the state directory, the KDC refuses it.
IFS= read -r given || true
if [ $# -ne 1 ] || [ "$1" != @PRINCIPAL@ ]; then
    echo "kinit unexpected" >> "$NODE_STATE/calls"
    exit 2
fi
if [ "$given" != "$(cat "$NODE_STATE/admin-password")" ] || [ -e "$NODE_STATE/kerberos-refused" ]; then
    echo "kinit refused" >> "$NODE_STATE/calls"
    echo "kinit: Password incorrect while getting initial credentials" >&2
    exit 1
fi
case $KRB5CCNAME in
    "$TMPDIR"/*) [ -f "$KRB5CCNAME" ] || { echo "kinit: no ticket file" >> "$NODE_STATE/calls"; exit 2; } ;;
    *) echo "kinit: ticket file outside TMPDIR" >> "$NODE_STATE/calls"; exit 2 ;;
esac
echo "synthetic ticket $1" > "$KRB5CCNAME"
echo "kinit $1" >> "$NODE_STATE/calls"
""",
    "kdestroy": r"""#!/bin/bash
# kdestroy removes the ticket file that KRB5CCNAME names.
if [ $# -ne 0 ] || [ -z "$KRB5CCNAME" ] || [ ! -f "$KRB5CCNAME" ]; then
    echo "kdestroy: no ticket" >> "$NODE_STATE/calls"
    exit 1
fi
rm -f "$KRB5CCNAME"
echo "kdestroy" >> "$NODE_STATE/calls"
""",
    "openssl": r"""#!/bin/bash
# openssl req -x509 ... -keyout <key> ... -out <certificate>
cat > /dev/null
[ "$1" = req ] || exit 2
key= out=
while [ $# -gt 0 ]; do
    case $1 in -keyout) key=$2; shift ;; -out) out=$2; shift ;; esac
    shift
done
cat "$NODE_STATE/private-key-text" > "$key"
echo "SYNTHETIC CERTIFICATE" > "$out"
echo "openssl req" >> "$NODE_STATE/calls"
""",
}

AWS_STUB = r'''
"""A stub of the AWS CLI's secretsmanager calls, for the domain admin node's user data."""
import json
import os
import sys

import jmespath

STATE = os.environ["NODE_STATE"]
WORLD_FILE = os.path.join(STATE, "aws.json")


def note(line):
    with open(os.path.join(STATE, "calls"), "a") as f:
        f.write(line + "\n")


def text(value):
    """The AWS CLI's text output of a --query result."""
    if isinstance(value, list):
        return "\t".join(text(v) for v in value)
    return "None" if value is None else str(value)


args = sys.argv[1:]
if len(args) < 2 or len(args) % 2:
    note("aws unexpected")
    sys.exit(2)
service, command = args[0], args[1]
options = {}
for key, value in zip(args[2::2], args[3::2]):
    if not key.startswith("--"):
        note("aws unexpected")
        sys.exit(2)
    options[key[2:]] = value
operation = "".join(word.capitalize() for word in command.split("-"))
with open(WORLD_FILE) as f:
    world = json.load(f)
arn = options.get("secret-id")
name = world["names"].get(arn, "unknown")
if service != "secretsmanager" or [operation, arn] not in world["allowed"]:
    note(f"aws {service} {command} {name}: denied")
    sys.stderr.write(f"An error occurred (AccessDeniedException) when calling the {operation} operation\n")
    sys.exit(254)
code = world["fail"].get(operation)
if code:
    note(f"aws {service} {command} {name}: {code}")
    sys.stderr.write(f"An error occurred ({code}) when calling the {operation} operation\n")
    sys.exit(254)
secret = world["secrets"][arn]
labels = secret["labels"]
if operation == "GetSecretValue":
    current = [v for v, stages in labels.items() if "AWSCURRENT" in stages]
    if not current:
        note(f"aws {service} {command} {name}: ResourceNotFoundException")
        sys.exit(254)
    with open(secret["value_file"]) as f:
        response = {"ARN": arn, "Name": name, "VersionId": current[0], "SecretString": f.read(),
                    "VersionStages": labels[current[0]]}
elif operation == "DescribeSecret":
    response = {"ARN": arn, "Name": name}
    if labels:
        response["VersionIdsToStages"] = labels
elif operation == "PutSecretValue":
    source = options["secret-string"]
    if not source.startswith("file://"):
        note(f"aws {service} {command} {name}: not a file")
        sys.exit(2)
    with open(source[len("file://"):]) as f:
        value = f.read()
    version = f"synthetic-version-{len(labels) + len(secret['earlier']) + 1}"
    for v, stages in list(labels.items()):
        stages[:] = [s for s in stages if s != "AWSPREVIOUS"]
        if "AWSCURRENT" in stages:
            stages[:] = ["AWSPREVIOUS" if s == "AWSCURRENT" else s for s in stages]
        if not stages:
            del labels[v]
            secret["earlier"].append(v)
    labels[version] = ["AWSCURRENT"]
    with open(os.path.join(STATE, f"put-{name}"), "w") as f:
        f.write(value)
    with open(WORLD_FILE, "w") as f:
        json.dump(world, f)
    response = {"ARN": arn, "Name": name, "VersionId": version, "VersionStages": ["AWSCURRENT"]}
else:
    note(f"aws {service} {command} {name}: unexpected")
    sys.exit(2)
note(f"aws {service} {command} {name}")
query = options.get("query")
result = jmespath.search(query, response) if query else response
print(text(result) if options.get("output") == "text" else json.dumps(result, indent=4))
'''

LDAP_STUB = r'''
"""Stubs of ldapsearch and ldapmodify for the domain admin node's user data. Each takes a Kerberos (GSSAPI) bind only,
with the ticket that the kinit stub stored in the file that KRB5CCNAME names and LDAPSASL_NOCANON=on, to the domain
controller that -H names, and refuses any other option. A user is in the state directory's account-<user> file: the
domain controller it was created on, and its userAccountControl."""
import os
import sys

STATE = os.environ["NODE_STATE"]
TOOL = os.path.basename(sys.argv[0])
BASE = "@BASE@"
PRINCIPAL = "@PRINCIPAL@"
OPTIONS = {"ldapsearch": {"-LLL": False, "-Q": False, "-Y": True, "-o": True, "-H": True, "-b": True},
           "ldapmodify": {"-Q": False, "-Y": True, "-H": True}}[TOOL]


def note(line):
    with open(os.path.join(STATE, "calls"), "a") as f:
        f.write(line + "\n")


def refuse(line, message, code):
    note(line)
    sys.stderr.write(message + "\n")
    sys.exit(code)


def account(user):
    path = os.path.join(STATE, "account-" + user)
    if not os.path.exists(path):
        return None
    dc, control = open(path).read().split()
    return dc, int(control)


def dn_of(user):
    return f"CN={user},OU=Users,OU=corp,{BASE}"


args, options, operands = sys.argv[1:], {}, []
while args:
    arg = args.pop(0)
    if not arg.startswith("-"):
        operands.append(arg)
    elif arg not in OPTIONS or (OPTIONS[arg] and not args):
        refuse(f"{TOOL} unexpected option {arg}", f"{TOOL}: invalid option -- {arg}", 2)
    else:
        options[arg] = args.pop(0) if OPTIONS[arg] else True
if options.get("-Y") != "GSSAPI" or not str(options.get("-H", "")).startswith("ldap://"):
    refuse(f"{TOOL} unexpected bind", f"{TOOL}: not a Kerberos bind", 2)
dc = options["-H"][len("ldap://"):]
ticket_file = os.environ.get("KRB5CCNAME", "")
ticket = open(ticket_file).read().strip() if ticket_file and os.path.isfile(ticket_file) else ""
if ticket != f"synthetic ticket {PRINCIPAL}":
    refuse(f"{TOOL}: no Kerberos ticket", "ldap_sasl_interactive_bind_s: Local error (-2)", 254)
if os.environ.get("LDAPSASL_NOCANON") != "on":
    refuse(f"{TOOL}: host name not taken as given", "ldap_sasl_interactive_bind_s: Local error (-2)", 254)

if TOOL == "ldapsearch":
    if options.get("-o") != "ldif-wrap=no" or options.get("-b") != BASE or len(operands) != 2 \
            or operands[1] != "userAccountControl" or not operands[0].startswith("(sAMAccountName=") \
            or not operands[0].endswith(")"):
        refuse("ldapsearch unexpected search", "ldapsearch: unexpected search", 2)
    user = operands[0][len("(sAMAccountName="):-1]
    note(f"ldapsearch {user} on {dc}")
    found = account(user)
    if found and found[0] == dc:
        print(f"dn: {dn_of(user)}")
        print(f"userAccountControl: {found[1]}")
        print()
    # A search reference, which AD returns for a search from the domain's root: not the entry.
    print(f"# refldap://DomainDnsZones.{dc.split('.', 1)[1]}/DC=DomainDnsZones,{BASE}")
    sys.exit(0)

lines = sys.stdin.read().split("\n")
if operands or len(lines) != 6 or not lines[0].startswith("dn: ") \
        or lines[1:3] != ["changetype: modify", "replace: userAccountControl"] \
        or not lines[3].startswith("userAccountControl: ") or lines[4:] != ["-", ""]:
    refuse("ldapmodify unexpected change", "ldapmodify: unexpected change", 2)
dn, value = lines[0][len("dn: "):], lines[3][len("userAccountControl: "):]
user = dn.split(",", 1)[0][len("CN="):]
found = account(user)
if not found or found[0] != dc or dn != dn_of(user):
    refuse(f"ldapmodify {user}: no such object", "ldap_modify: No such object (32)", 32)
if os.path.exists(os.path.join(STATE, "modify-refused")):
    refuse(f"ldapmodify {user}: refused", "ldap_modify: Insufficient access (50)", 50)
if os.path.exists(os.path.join(STATE, "modify-not-kept")):
    note(f"ldapmodify {user} userAccountControl {value}: not kept")
    sys.exit(0)
with open(os.path.join(STATE, "account-" + user), "w") as f:
    f.write(f"{dc} {int(value)}\n")
note(f"ldapmodify {user} userAccountControl {value}")
print(f'modifying entry "{dn}"')
'''

for _name in ("adcli", "kinit"):
    STUBS[_name] = STUBS[_name].replace("@SECOND_DC@", DOMAIN_CONTROLLERS[1]).replace("@PRINCIPAL@", PRINCIPAL)
LDAP_STUB = LDAP_STUB.replace("@BASE@", BASE).replace("@PRINCIPAL@", PRINCIPAL)


def render_sub(sub, values: dict) -> str:
    """The text that Fn::Sub gives, with each variable from `values` (its own map's entries resolved through `values`
    too); ${!Name} gives ${Name}, as in CloudFormation."""
    text, variables = (sub[0], sub[1]) if isinstance(sub, list) else (sub, {})

    def value_of(expression):
        if isinstance(expression, dict) and set(expression) == {"Ref"}:
            return values[expression["Ref"]]
        if isinstance(expression, dict) and set(expression) == {"Fn::GetAtt"}:
            return values[".".join(expression["Fn::GetAtt"])]
        raise AssertionError(f"unexpected variable value {expression!r}")

    def substitute(match):
        name = match.group(1)
        if name.startswith("!"):
            return "${" + name[1:] + "}"
        return value_of(variables[name]) if name in variables else values[name]

    return re.sub(r"\$\{([^}]+)\}", substitute, text)


def render(template: dict = TEMPLATE) -> str:
    """The domain admin node's user data, as CloudFormation renders it with VALUES."""
    sub = template["Resources"]["AdDomainAdminNode"]["Properties"]["UserData"]["Fn::Base64"]["Fn::Sub"]
    return render_sub(sub, VALUES)


def as_list(value) -> list:
    return value if isinstance(value, list) else [value]


def node_role_grants(template: dict = TEMPLATE) -> list:
    """The (Secrets Manager operation, secret ARN) pairs that the node's role allows: JoinRole's inline policies, on
    the secrets of ARNS. A grant on any other resource, a wildcard included, is left out, so the stub refuses it."""
    grants = []
    for policy in template["Resources"]["JoinRole"]["Properties"].get("Policies", []):
        for statement in policy["PolicyDocument"]["Statement"]:
            if statement.get("Effect") != "Allow":
                continue
            for action in as_list(statement["Action"]):
                if not action.startswith("secretsmanager:"):
                    continue
                for resource in as_list(statement["Resource"]):
                    if isinstance(resource, dict) and set(resource) == {"Ref"} and resource["Ref"] in ARNS:
                        grants.append([action.split(":", 1)[1], ARNS[resource["Ref"]]])
    return grants


def host_tools(tools: Path) -> Path:
    """`tools`, filled with links to the host's commands, without the HIDDEN ones."""
    tools.mkdir(parents=True, exist_ok=True)
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        try:
            entries = list(os.scandir(directory or "."))
        except OSError:
            continue
        for entry in entries:
            link = tools / entry.name
            if entry.name in HIDDEN or link.is_symlink():
                continue
            try:
                if entry.is_file() and os.access(entry.path, os.X_OK):
                    link.symlink_to(entry.path)
            except OSError:
                continue
    return tools


@dataclass
class Node:
    """What the node finds: the directory's users, and each certificate secret's version labels (version id -> its
    staging labels, as DescribeSecret lists them; {} for a secret with no value). `fail` makes every call of an
    operation fail with an AWS error code. `join_refused` makes the directory refuse the admin password at the domain
    join, as it refuses a password that its password policy has expired. The last four make one step of setting
    ReadOnlyUser's password not to expire fail."""
    users: list = field(default_factory=lambda: ["Admin"])
    certificate_labels: dict = field(default_factory=dict)
    private_key_labels: dict = field(default_factory=dict)
    fail: dict = field(default_factory=dict)
    join_refused: bool = False
    no_domain_controller: bool = False   # adcli info names no domain controller
    kerberos_refused: bool = False       # the KDC refuses the admin password at kinit
    modify_refused: bool = False         # the directory refuses the change of userAccountControl
    modify_not_kept: bool = False        # the directory answers the change, and does not keep it


def first_node() -> Node:
    """The first node of a stack: the directory has its Admin only, and the two certificate secrets have no value."""
    return Node()


def replacement_node(certificate_labels: dict | None = None) -> Node:
    """A node that replaces the first one at a stack update: ReadOnlyUser and user000 exist, and the two certificate
    secrets have a current version."""
    return Node(users=["Admin", "ReadOnlyUser", "user000"],
                certificate_labels=certificate_labels or {"synthetic-certificate-v1": ["AWSCURRENT"]},
                private_key_labels={"synthetic-private-key-v1": ["AWSCURRENT"]})


@dataclass
class Result:
    """What a run did. The fields that hold the admin password or the private key, or may hold them, are left out of
    the result's repr, which pytest prints when an assert on a result fails."""
    returncode: int
    signal: str | None          # the exit code cfn-signal sent, None when the script sent no signal
    calls: list                 # each stub's note, in order
    users: list                 # the directory's users after the run
    accounts: dict              # user -> (the domain controller it was created on, its userAccountControl)
    left_in_tmp: list           # what the run left in TMPDIR, the Kerberos ticket's file included
    labels: dict                # secret name -> its version labels after the run
    left_in_working_directory: list
    puts: dict = field(repr=False)            # secret name -> the value put into it
    output: str = field(repr=False)           # everything the script and its stubs printed or logged
    admin_password: str = field(repr=False)
    private_key: str = field(repr=False)

    def operations(self, prefix: str) -> list:
        return [c for c in self.calls if c.startswith(prefix)]


def runnable_copy(script: str, work: Path) -> str:
    """The script with each path of MOVED replaced by its stand-in under `work`; the copy differs from the script in
    those paths alone."""
    copy = script
    for path, (stand_in, count) in MOVED.items():
        assert script.count(path) == count, f"the script names {path} {script.count(path)} times, not {count}"
        copy = copy.replace(path, str(work / stand_in))
    back = copy
    for path, (stand_in, _) in MOVED.items():
        back = back.replace(str(work / stand_in), path)
    assert back == script, "the copy differs from the script in more than the moved paths"
    return copy


def run(node: Node, work: Path, tools: Path, template: dict = TEMPLATE) -> Result:
    """Run the node's user data on `node`, in `work` (a new directory), with the host commands linked in `tools`."""
    script = render(template)
    lines = script.splitlines()
    assert lines[0] == "#!/bin/bash -e" and lines[1] == "set -o pipefail", lines[:2]
    stubs, state, cwd, tmp = work / "stubs", work / "state", work / "cwd", work / "tmp"
    for directory in (stubs, state, cwd, tmp):
        directory.mkdir(parents=True)
    for name, text in STUBS.items():
        (stubs / name).write_text(text)
        (stubs / name).chmod(0o755)
    (stubs / "aws").write_text(f"#!{sys.executable}\n{AWS_STUB}")
    (stubs / "aws").chmod(0o755)
    for name in ("ldapsearch", "ldapmodify"):
        (stubs / name).write_text(f"#!{sys.executable}\n{LDAP_STUB}")
        (stubs / name).chmod(0o755)

    admin_password = "Pw-" + secrets.token_urlsafe(18)
    private_key = "SYNTHETIC-PRIVATE-KEY-" + secrets.token_hex(16)
    for name, value in (("admin-password", admin_password), ("private-key-text", private_key)):
        (state / name).write_text(value)
        (state / name).chmod(0o600)
    (state / "users").write_text("".join(f"{user}\n" for user in node.users))
    for user in node.users:
        if user != "Admin":
            (state / f"account-{user}").write_text(f"{DOMAIN_CONTROLLERS[0]} 512\n")
    for flag, name in ((node.join_refused, "join-refused"), (node.no_domain_controller, "no-domain-controller"),
                       (node.kerberos_refused, "kerberos-refused"), (node.modify_refused, "modify-refused"),
                       (node.modify_not_kept, "modify-not-kept")):
        if flag:
            (state / name).write_text("")
    (state / "ifcfg-eth0").write_text("PEERDNS=yes\n")
    (state / "calls").write_text("")
    names = {arn: name for name, arn in ARNS.items()}
    world = {
        "allowed": node_role_grants(template),
        "names": names,
        "fail": node.fail,
        "secrets": {
            ARNS["AdminPasswordSecret"]: {"labels": {"synthetic-admin-v1": ["AWSCURRENT"]}, "earlier": [],
                                          "value_file": str(state / "admin-password")},
            ARNS["DomainCertificateSecret"]: {"labels": {k: list(v) for k, v in node.certificate_labels.items()},
                                              "earlier": []},
            ARNS["DomainPrivateKeySecret"]: {"labels": {k: list(v) for k, v in node.private_key_labels.items()},
                                             "earlier": []},
        },
    }
    (state / "aws.json").write_text(json.dumps(world))
    copy = work / "user-data.sh"
    copy.write_text(runnable_copy(script, work))

    env = {"PATH": f"{stubs}{os.pathsep}{tools}", "HOME": str(work), "LC_ALL": "C", "TMPDIR": str(tmp),
           "NODE_STATE": str(state)}
    proc = subprocess.run([BASH, "-e", str(copy)], cwd=cwd, env=env, capture_output=True, text=True,
                          errors="replace", timeout=120)
    after = json.loads((state / "aws.json").read_text())
    signal = (state / "signal").read_text().strip() if (state / "signal").exists() else None
    output = proc.stdout + proc.stderr + "".join(
        (state / name).read_text(errors="replace") for name in ("user-data.log", "console.log", "calls")
        if (state / name).exists())
    return Result(
        returncode=proc.returncode,
        signal=signal,
        calls=(state / "calls").read_text().splitlines(),
        users=(state / "users").read_text().split(),
        accounts={p.name[len("account-"):]: (p.read_text().split()[0], int(p.read_text().split()[1]))
                  for p in sorted(state.glob("account-*"))},
        left_in_tmp=sorted(p.name for p in tmp.iterdir()),
        labels={names[arn]: s["labels"] for arn, s in after["secrets"].items()},
        puts={p.name[len("put-"):]: p.read_text() for p in state.glob("put-*")},
        output=output,
        admin_password=admin_password,
        private_key=private_key,
        left_in_working_directory=sorted(p.name for p in cwd.iterdir()),
    )
