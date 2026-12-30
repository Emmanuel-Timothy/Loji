"""PC security checkup. Reads Windows settings and reports, never changes anything.

The questions to Windows are the fixed scripts below. Nothing the model or a message says ends up in them.
What Windows won't tell a normal user is listed as "couldn't check", never guessed.
"""
from __future__ import annotations

import datetime as _dt
import ipaddress
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .report_language import translate
from .safety import BRANDS, DANGER, MARK, NOTE, SUSPICIOUS, Finding, _owns, _show, registered

# Single quotes only: these go through the command line. Every script prints one JSON object.
PROBES: dict[str, tuple[int, str]] = {
    "defender": (40, r"""
$s = Get-MpComputerStatus
@{ on = [bool]$s.AntivirusEnabled; realtime = [bool]$s.RealTimeProtectionEnabled; mode = [string]$s.AMRunningMode;
   tamper = [bool]$s.IsTamperProtected; signature_age = [int64]$s.AntivirusSignatureAge; scan_age = [int64]$s.QuickScanAge;
   full_scan_age = [int64]$s.FullScanAge }"""),
    "antivirus": (40, r"""
@{ products = @(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct |
   ForEach-Object {
     $p = [Environment]::ExpandEnvironmentVariables([string]$_.pathToSignedReportingExe).Trim([char]34)
     @{ name = [string]$_.displayName; on = (($_.productState -band 0x1000) -ne 0);
        gone = [bool]($p -match '^[A-Za-z]:' -and -not (Test-Path -LiteralPath $p)) } }) }"""),
    "firewall": (40, r"""
@{ profiles = @(Get-NetFirewallProfile | ForEach-Object { @{ name = [string]$_.Name; on = ([string]$_.Enabled -eq 'True') } }) }"""),
    # Straight from the registry: the firewall's own objects don't say that a rule is for one store app only.
    "rules": (40, r"""
$k = Get-Item 'HKLM:\SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules'
@{ lines = @($k.GetValueNames() | ForEach-Object { [string]$k.GetValue($_) } | Where-Object { $_ -match '\|Active=TRUE\|' -and $_ -match '\|Dir=In\|' }) }"""),
    "windows": (40, r"""
function V($path, $name) { (Get-ItemProperty -Path $path -Name $name -ErrorAction SilentlyContinue).$name }
$nt = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
$pol = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System'
@{ build = [int](V $nt 'CurrentBuildNumber'); version = [string](V $nt 'DisplayVersion');
   uac = V $pol 'EnableLUA'; uac_prompt = V $pol 'ConsentPromptBehaviorAdmin';
   rdp_off = V 'HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server' 'fDenyTSConnections';
   smb1 = V 'HKLM:\SYSTEM\CurrentControlSet\Services\LanmanServer\Parameters' 'SMB1';
   secure_boot = V 'HKLM:\SYSTEM\CurrentControlSet\Control\SecureBoot\State' 'UEFISecureBootEnabled';
   restart = [bool]((Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired') -or
                    (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending'));
   bitlocker = (New-Object -ComObject Shell.Application).NameSpace($env:SystemDrive + '\').Self.ExtendedProperty('System.Volume.BitLockerProtection') }"""),
    # Online = $false: answers from what Windows already knows, without going to the internet.
    "updates": (90, r"""
$q = (New-Object -ComObject Microsoft.Update.Session).CreateUpdateSearcher()
$n = $q.GetTotalHistoryCount()
$last = $null
if ($n -gt 0) {
  $last = $q.QueryHistory(0, [Math]::Min($n, 200)) | Where-Object { $_.ResultCode -eq 2 -and $_.Title -match 'KB\d{6,}' -and
    $_.Title -notmatch 'KB2267602|KB4052623|KB890830|KB5007651' } | Sort-Object Date -Descending | Select-Object -First 1 }
$q.Online = $false
$waiting = $null
$drivers = @()
try {
  $all = @($q.Search('IsInstalled=0 and IsHidden=0').Updates | ForEach-Object { $_ })
  $waiting = @($all | Where-Object { $_.Type -ne 2 } | ForEach-Object { [string]$_.Title })
  $drivers = @($all | Where-Object { $_.Type -eq 2 } | ForEach-Object { [string]$_.Title }) } catch { }
@{ drivers = $drivers; last = $(if ($last) { $last.Date.ToString('yyyy-MM-dd') } else { $null }); waiting = $waiting }"""),
    "startup": (90, r"""
function Off($name, $keys) { foreach ($k in $keys) {
    $b = (Get-ItemProperty -Path $k -ErrorAction SilentlyContinue).$name
    if ($b -is [byte[]] -and ($b[0] -band 1)) { return $true } } ; $false }
function Program($c) {
  $c = [Environment]::ExpandEnvironmentVariables([string]$c).Trim()
  if ($c.StartsWith([string][char]34)) { return $c.Split([char]34)[1] }
  if (Test-Path -LiteralPath $c -PathType Leaf) { return $c }
  if ($c -match '^(.+?\.(exe|com|bat|cmd|vbs|js|ps1|lnk|scr))(\s|$)') { return $matches[1] }
  $c.Split(' ')[0] }
function Look($name, $command, $where, $off) {
  $p = Program $command
  if ($p -and -not (Split-Path $p -IsAbsolute)) { $g = Get-Command $p -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1; if ($g) { $p = $g.Path } }
  $there = [bool]($p -and (Test-Path -LiteralPath $p -PathType Leaf))
  $sig = if ($there) { Get-AuthenticodeSignature -LiteralPath $p } else { $null }
  @{ name = [string]$name; command = [string]$command; program = [string]$p; where = $where; off = $off; exists = $there;
     signature = [string]$sig.Status; signer = $(if ($sig.SignerCertificate) { $sig.SignerCertificate.GetNameInfo('SimpleName', $false) } else { '' }) } }
$items = @()
$approved = 'SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved'
foreach ($k in 'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run', 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run',
               'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Run', 'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\RunOnce') {
  $key = Get-Item -Path $k -ErrorAction SilentlyContinue
  if ($key) { foreach ($v in $key.GetValueNames()) { if ($v) {
    $items += Look $v $key.GetValue($v) 'startup' (Off $v @(('HKCU:\' + $approved + '\Run'), ('HKLM:\' + $approved + '\Run'), ('HKLM:\' + $approved + '\Run32'))) } } } }
$shell = New-Object -ComObject WScript.Shell
foreach ($d in [Environment]::GetFolderPath('Startup'), [Environment]::GetFolderPath('CommonStartup')) {
  if ($d) { foreach ($f in Get-ChildItem -LiteralPath $d -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -ne 'desktop.ini' }) {
    $c = $f.FullName
    if ($f.Extension -eq '.lnk') { $l = $shell.CreateShortcut($f.FullName); if ($l.TargetPath) { $c = ([string][char]34) + $l.TargetPath + ([string][char]34) + ' ' + $l.Arguments } }
    $items += Look $f.Name $c 'startup' (Off $f.Name @(('HKCU:\' + $approved + '\StartupFolder'), ('HKLM:\' + $approved + '\StartupFolder'))) } } }
foreach ($t in Get-ScheduledTask -ErrorAction SilentlyContinue | Where-Object { $_.TaskPath -notlike '\Microsoft\*' -and $_.State -ne 'Disabled' }) {
  foreach ($a in $t.Actions) { if ($a.Execute) {
    $x = ([string]$a.Execute).Trim([char]34)
    $items += Look $t.TaskName (([string][char]34) + $x + ([string][char]34) + ' ' + $a.Arguments) 'schedule' $false } } }
@{ items = @($items) }"""),
}
_FRAME = ("$ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'; "
          "[Console]::OutputEncoding = New-Object Text.UTF8Encoding $false; $r = & {%s\n}; ConvertTo-Json -InputObject $r -Depth 5 -Compress")


def ask_windows(name: str) -> dict | None:
    """One probe. None = Windows gave no usable answer."""
    seconds, script = PROBES[name]
    exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    # a PowerShell 7 parent leaves its own module path behind, which breaks the modules of this one
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    try:
        out = subprocess.run([str(exe), "-NoProfile", "-NonInteractive", "-Command", _FRAME % script], capture_output=True,
                             stdin=subprocess.DEVNULL, timeout=seconds, env=env,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        data = json.loads(out.decode("utf-8-sig", "replace"))
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def open_ports() -> dict | None:
    import psutil
    try:
        connections = psutil.net_connections("tcp")
    except (psutil.Error, OSError):
        return None
    out = {}
    for c in connections:
        if c.status != psutil.CONN_LISTEN:
            continue
        program = path = ""
        try:
            process = psutil.Process(c.pid) if c.pid else None
            program = process.name() if process else ""
            path = process.exe() if process else ""
        except (psutil.Error, OSError):
            pass
        key = (c.laddr.port, program, path)
        out[key] = out.get(key, False) or not ipaddress.ip_address(c.laddr.ip.split("%")[0]).is_loopback
    return {"ports": [{"port": p, "program": n, "path": x, "network": net} for (p, n, x), net in sorted(out.items())]}


def hosts_file() -> dict | None:
    path = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/drivers/etc/hosts"
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        lines = []
    except OSError:
        return None
    out = []
    for line in lines:
        parts = line.split("#")[0].split()
        out += [(parts[0], h) for h in parts[1:]] if len(parts) > 1 else []
    return {"entries": out}


def gather() -> dict[str, dict | None]:
    jobs = {**{n: (lambda n=n: ask_windows(n)) for n in PROBES}, "ports": open_ports, "hosts": hosts_file}
    with ThreadPoolExecutor(4) as pool:
        running = {n: pool.submit(f) for n, f in jobs.items()}
        return {n: f.result() for n, f in running.items()}


# ---- judging (no Windows needed) -----------------------------------------------------
RISKY_PORTS = {21: "FTP file sharing", 22: "SSH remote login", 23: "Telnet", 3389: "Remote Desktop", 5800: "VNC remote control",
               5900: "VNC remote control", 5985: "Windows remote management", 5986: "Windows remote management",
               11434: "Ollama, Loji's model", 8765: "Loji's core", 8642: "Hermes, Loji's tools",
               3306: "a MySQL database", 33060: "a MySQL database", 5432: "a Postgres database", 6379: "a Redis database", 27017: "a MongoDB database"}
WINDOWS_PORTS = {135, 137, 138, 139, 445, 2869, 5040, 5357, 7680}
WINDOWS_PROGRAMS = {"", "system", "svchost.exe", "lsass.exe", "wininit.exe", "services.exe", "spoolsv.exe", "system idle process"}
_TEMP = re.compile(r"\\(?:temp|tmp|downloads|public|\$recycle\.bin)\\|\\windows\\(?:tasks|debug)\\", re.IGNORECASE)
_HIDDEN = re.compile(r"-e(?:nc\w*|c)?\s+[A-Za-z0-9+/=]{20,}|-w\w*\s+(?:hidden|1)\b|\b(?:mshta|regsvr32|bitsadmin)\b|downloadstring|\biex\b|"
                     r"https?://", re.IGNORECASE)
_SCRIPTS = re.compile(r"\.(?:vbs|vbe|js|jse|wsf|hta|ps1|scr)(?:\"|\s|$)", re.IGNORECASE)


def firewall_rules(lines: list[str]) -> list[dict]:
    """Inbound rules for TCP or any protocol. "v2.31|Action=Allow|Active=TRUE|Dir=In|Protocol=6|LPort=3306|Name=MySQL|"
    Rules that only count for one Windows service or store app are left out."""
    out = []
    for line in lines:
        fields: dict[str, list[str]] = {}
        for part in line.split("|"):
            key, _, value = part.partition("=")
            fields.setdefault(re.sub(r"\d*_\d+$", "", key), []).append(value)
        first = {k: v[0] for k, v in fields.items()}
        if first.get("Protocol", "6") != "6" or first.get("Svc", "*") not in ("", "*") or "AppPkgId" in fields or "PFN" in fields:
            continue
        out.append({"name": first.get("Name", ""), "allow": first.get("Action") == "Allow", "ports": ",".join(fields.get("LPort", [])),
                    "program": os.path.expandvars(first.get("App", "")), "limited": any(k in fields for k in ("RA4", "RA6", "RA42", "RA62", "Profile", "IF", "IFType"))})
    return out


def _rule_fits(rule: dict, port: dict) -> bool:
    program = rule["program"].lower()
    if program and program != (port["program"].lower() if program == "system" else port.get("path", "").lower()):
        return False
    for part in (rule["ports"] or "*").split(","):
        low, _, high = part.strip().partition("-")
        if low == "*" or low.isdigit() and int(low) <= port["port"] <= int(high if high.isdigit() else low):
            return True
    return False


def let_in(port: dict, rules: list[dict] | None) -> str | None:
    """Name of the firewall rule that lets other devices reach this port, "" when there is none, None when unknown."""
    if rules is None:
        return None
    fits = [r for r in rules if _rule_fits(r, port)]
    if any(not r["allow"] and not r["limited"] for r in fits):     # blocking wins
        return ""
    return next((r["name"] or "without a name" for r in fits if r["allow"]), "")


def judge(facts: dict[str, dict | None], today: _dt.date | None = None) -> tuple[list[Finding], list[str]]:
    """(findings, what could not be checked). The warnings come out most important first."""
    today = today or _dt.date.today()
    found: list[Finding] = []
    unknown: list[str] = []

    def add(level: int, text: str) -> None:
        found.append(Finding(level, text))

    # antivirus: Defender steps aside when another one is installed
    d, av = facts.get("defender"), facts.get("antivirus")
    others = [p for p in (av or {}).get("products") or [] if "defender" not in p["name"].lower() and not p.get("gone")]
    active = [_show(p["name"], 40) for p in others if p["on"]]
    if d and d["realtime"]:
        add(NOTE, "Microsoft Defender is on and watching.")
        if d["signature_age"] > 7:
            add(SUSPICIOUS, f"Defender's virus list is {_days(d['signature_age'])} old." if d["signature_age"] < 10_000 else "Defender has no virus list yet.")
        scans = min(d["scan_age"], d["full_scan_age"])
        if scans >= 30:
            add(SUSPICIOUS if scans < 10_000 else NOTE, f"The last virus scan was {scans} days ago." if scans < 10_000 else "I see no finished virus scan.")
        if not d["tamper"]:
            add(SUSPICIOUS, "Defender's Tamper Protection is off, so malware could switch Defender off.")
    elif active:
        add(NOTE, f"{', '.join(active)} is your active antivirus.")
    elif d:
        add(DANGER, "Your antivirus isn't watching: Defender's real-time protection is off. Turn it on in Windows Security.")
    else:
        unknown.append("antivirus")

    fw = (facts.get("firewall") or {}).get("profiles")
    if fw:
        off = [p["name"] for p in fw if not p["on"]]
        if off:
            add(DANGER if "Public" in off or "Private" in off else SUSPICIOUS, f"The Windows firewall is off for: {', '.join(off)} networks.")
        else:
            add(NOTE, "The Windows firewall is on for every network.")
    else:
        unknown.append("firewall")

    p = facts.get("ports")
    if p:
        rules = firewall_rules(facts["rules"]["lines"]) if facts.get("rules") else None
        blocked: dict[str, list[int]] = {}
        unclear: dict[str, list[int]] = {}
        opened: dict[str, list[int]] = {}
        risky: dict[tuple[str, str | None], list[int]] = {}
        for x in p["ports"]:
            if not x["network"] or x["port"] not in RISKY_PORTS and (
                    x["port"] in WINDOWS_PORTS or x["program"].lower() in WINDOWS_PROGRAMS):
                continue
            rule = let_in(x, rules)
            if x["port"] in RISKY_PORTS and rule != "":
                risky.setdefault((RISKY_PORTS[x["port"]], rule), []).append(x["port"])
            else:
                (unclear if rule is None else opened if rule else blocked).setdefault(_show(x["program"], 30), []).append(x["port"])
        merged: dict[str, tuple[list[int], list[str]]] = {}
        for (what, rule), numbers in risky.items():
            entry = merged.setdefault(what, ([], []))
            entry[0].extend(numbers)
            entry[1].extend([_show(rule, 40)] if rule else [])
        for what, (numbers, names) in merged.items():
            where = f"port{'s' if len(numbers) > 1 else ''} {' and '.join(map(str, numbers))}"
            if names:
                quoted = " and ".join(f'"{n}"' for n in dict.fromkeys(names))
                own = not any(n.startswith("@") for n in names)      # Windows's own rules have no readable name here
                add(SUSPICIOUS, f"Other devices on your network can reach {what} ({where}). If only this PC uses it, turn "
                                + (f"off the firewall rule{'s' if len(set(names)) > 1 else ''} {quoted} in Windows Defender Firewall, Advanced settings, Inbound Rules." if own else "it off in Windows."))
            else:
                add(SUSPICIOUS, f"{what[0].upper() + what[1:]} listens to your network ({where}). I couldn't tell if the firewall blocks it.")
        for programs, meaning in ((opened, "Other devices on your network can also reach"), (blocked, "Listening, but I found no firewall rule that lets others in"),
                                  (unclear, "Also listening to your network")):
            if programs:
                shown = "; ".join(f"{n or 'unknown'} ({', '.join(map(str, ports[:3]))}{' and more' if len(ports) > 3 else ''})"
                                  for n, ports in list(programs.items())[:8])
                add(NOTE, f"{meaning}: {shown}{' and more' if len(programs) > 8 else ''}.")
        if not (risky or opened or blocked or unclear):
            add(NOTE, "Only Windows itself listens to your network.")
    else:
        unknown.append("open ports")

    w = facts.get("windows")
    if w:
        if 0 < w["build"] < 22000:
            add(SUSPICIOUS, "This is Windows 10 or older. Microsoft ended its normal security updates in October 2025.")
        if w["restart"]:
            add(SUSPICIOUS, "Windows needs a restart to finish installing updates.")
        if w["uac"] == 0:
            add(DANGER, "User Account Control is off, so any program gets full rights without asking.")
        elif w["uac_prompt"] == 0:
            add(SUSPICIOUS, 'Windows gives programs admin rights without asking. Search Windows for "User Account Control" and move the slider up.')
        if w["rdp_off"] == 0:
            add(SUSPICIOUS, "Remote Desktop is on. Turn it off if you don't use it.")
        if w["smb1"] == 1:
            add(DANGER, "The old file sharing protocol SMB1 is on. WannaCry spread through it.")
        if w["secure_boot"] == 0:
            add(SUSPICIOUS, "Secure Boot is off.")
        if w["bitlocker"] in (1, 3, 5):
            add(NOTE, "The Windows drive is encrypted.")
        elif w["bitlocker"] == 2:
            add(NOTE, "The Windows drive isn't encrypted. That matters if the PC could be stolen.")
        else:
            unknown.append("drive encryption")
        if w["secure_boot"] is None:
            unknown.append("Secure Boot")
    else:
        unknown.append("Windows settings")

    u = facts.get("updates")
    if u and u["last"]:
        age = (today - _dt.date.fromisoformat(u["last"])).days
        add(SUSPICIOUS if age > 45 else NOTE, f"The last Windows update was installed {_days(age)} ago ({u['last']}).")
    else:
        unknown.append("last Windows update")
    if u and u["waiting"] is not None:
        waiting = [u["waiting"]] if isinstance(u["waiting"], str) else u["waiting"]
        if waiting:
            add(SUSPICIOUS, f"{len(waiting)} update{'s are' if len(waiting) > 1 else ' is'} waiting: {'; '.join(_show(t, 70) for t in waiting[:3])}"
                            + ("; and more." if len(waiting) > 3 else "."))
        elif not u.get("drivers"):
            add(NOTE, "Windows knows of no waiting updates.")
        drivers = [u["drivers"]] if isinstance(u.get("drivers"), str) else u.get("drivers") or []
        if drivers:
            add(NOTE, f"No hurry: {len(drivers)} driver update{'s' if len(drivers) > 1 else ''} waiting ({_show(drivers[0], 60)}{' and more' if len(drivers) > 1 else ''}).")
    else:
        unknown.append("waiting updates")

    s = facts.get("startup")
    if s:
        items = [i for i in s["items"] if not i["off"]]
        for i in items:
            name = f"{'The scheduled task' if i['where'] == 'schedule' else 'The startup program'} \"{_show(i['name'], 50)}\""
            trusted = i["signature"] == "Valid"
            if _HIDDEN.search(i["command"]) and not (trusted and re.search(r"https?://", i["command"]) and not re.search(
                    r"\\(?:powershell|pwsh|mshta|regsvr32|cmd|bitsadmin|rundll32|wscript|cscript)\.exe", i["program"], re.IGNORECASE)):
                add(DANGER, f"{name} runs a hidden or downloaded command: {_show(i['command'], 120)}")
            elif i["signature"] == "HashMismatch":
                add(DANGER, f"{name} was changed after its maker signed it: {_show(i['program'], 100)}")
            elif i["exists"] and not trusted and _TEMP.search(i["program"]):
                add(DANGER, f"{name} has no valid signature and runs from an odd folder: {_show(i['program'], 100)}")
            elif _SCRIPTS.search(i["command"]):
                add(SUSPICIOUS, f"{name} runs a script: {_show(i['command'], 100)}")
            elif i["exists"] and not trusted:
                add(NOTE, f"{name} isn't signed by a known maker. Do you recognise it? {_show(i['program'], 100)}")
        names = list(dict.fromkeys(_show(i["name"], 30) for i in items if i["where"] == "startup"))
        add(NOTE, f"{len(names)} programs start with Windows" + (f": {', '.join(names[:12])}{' and more' if len(names) > 12 else ''}." if names else "."))
    else:
        unknown.append("startup programs")

    h = facts.get("hosts")
    if h is None:
        unknown.append("hosts file")
    else:
        moved = [(ip, name) for ip, name in h["entries"] if not re.match(r"127\.|0\.0\.0\.0$|::1?$|f[ef]", ip, re.IGNORECASE)
                 and not name.lower().endswith((".docker.internal", ".local", ".test", ".lan"))]
        if moved:
            known = [x for x in moved if any(_owns(brand, registered(x[1].lower())) for brand in BRANDS)]
            ip, name = (known or moved)[0]
            count = f"{len(moved)} site names, such as {_show(name, 60).replace('.', '[.]')}," if len(moved) > 1 else _show(name, 60).replace(".", "[.]")
            add(DANGER if known else SUSPICIOUS, f"The hosts file sends {count} to {ip.replace('.', '[.]')}. "
                "Some programs and blocklists do that on purpose. If you don't know where it comes from, it's a warning sign.")
    return found, unknown


def _days(n: int) -> str:
    return "0 days" if n <= 0 else f"{n} day{'s' if n != 1 else ''}"


_HEAD = {"English": ("PC checkup", "I only looked and changed nothing.", "Needs your attention", "nothing urgent found", "Couldn't check"),
         "Indonesian": ("Cek PC", "Aku cuma lihat, tidak mengubah apa pun.", "Perlu kamu perhatikan", "tidak ada yang mendesak", "Tidak bisa dicek"),
         "Chinese": ("电脑检查", "我只是看了看，什么都没改。", "需要你注意", "没有发现紧急问题", "无法检查")}


def render_checkup(found: list[Finding], unknown: list[str], language: str = "English") -> str:
    title, only_looked, attention, fine, couldnt = _HEAD.get(language, _HEAD["English"])
    warnings = sorted((f for f in found if f.level > NOTE), key=lambda f: -f.level)
    lines = [f"{MARK} {title}: {f'{attention} ({len(warnings)})' if warnings else fine}{'。' if language == 'Chinese' else '. '}{only_looked}"]
    lines += [("⛔ " if f.level == DANGER else "⚠️ ") + translate(f.text, language) for f in warnings]
    lines += ["• " + translate(f.text, language) for f in found if f.level == NOTE]
    if unknown:
        lines.append(f"{couldnt}: {', '.join(translate(u, language) for u in unknown)}{'。' if language == 'Chinese' else '.'}")
    return "\n".join(lines)


_PC = r"(?:pc|computer|laptop|machine|komputer)"
_ASKS = re.compile(
    rf"\b(?:check|scan|inspect|audit)\s+(?:up\s+)?(?:on\s+)?(?:my|this|the)\s+{_PC}(?:\s*(?:$|[?.!,])|\b[^.\n]{{0,60}}\b(?:security|secure|safe\w*|virus\w*|malware|"
    r"threats?|hack\w*|ports?|firewall|startup|vulnerab\w*|updates?))"
    rf"|\b(?:is|am|are|was|has|does)\b[^.\n]{{0,15}}\b(?:my|this)\s+{_PC}\b[^.\n]{{0,40}}\b(?:safe|secure|protected|infected|hacked|compromised|virus\w*|malware)\b"
    rf"|\b(?:security|safety)\s+(?:check(?:-?\s?up)?|scan|audit)\b(?=[^.\n]{{0,30}}(?:\b(?:my|this)\s+{_PC}\b|$|[?.!]))|\b(?:my\s+)?{_PC}(?:['’]s)?\s+(?:security\s+)?check-?\s?up\b"
    r"|\b(?:am i|have i been|was i|did i get) (?:being )?hacked\b"
    r"|\b(?:is|are|do i have|does|which|what|any|show|list|check)\b[^.\n]{0,30}\bmy (?:pc['’]s |computer['’]s )?(?:windows )?(?:firewall|open ports|startup (?:programs|apps)|antivirus|defender)\b"
    rf"|\b(?:open ports|startup (?:programs|apps))\b[^.\n]{{0,20}}\b(?:on|of|in) (?:my|this) {_PC}\b"
    rf"|\b(?:cek|periksa|scan|check)\b[^.\n]{{0,25}}\b{_PC}(?:-?\s?(?:ku|nya))?\b(?:\s*(?:$|[?.!,])|\s+(?:ini|aku|saya|gue|dong|ya)\b|[^.\n]{{0,40}}\b(?:aman|keamanan|virus|port|firewall))"
    rf"|\b(?:cek|periksa)\b[^.\n]{{0,10}}\bkeamanan\b[^.\n]{{0,20}}\b{_PC}\w*|\b(?:pc|laptop|komputer)(?:-?\s?(?:ku|nya))?\b(?:\s+(?:ini|aku|saya|gue))?\s+(?:\w+\s+)?(?:aman|kena virus|diretas|kena hack)\b"
    r"|(?:检查|体检|扫描)(?:一下)?(?:我的|这台)?(?:电脑|计算机)|(?:我的|这台)?电脑(?:的)?(?:安全吗|安不安全|有(?:没有)?病毒|被黑|安全检查|体检)|(?:我的|电脑).{0,4}(?:防火墙|开放端口|启动项)",
    re.IGNORECASE)
# learning about it, or this PC's speed and space: other tools do that
_NOT_ASKING = re.compile(r"\b(?:how (?:do|can|to|does)|what is a|what's a|explain|bagaimana|gimana cara|cara)\b|怎么|如何|什么是", re.IGNORECASE)


def asks_for_checkup(message: str) -> bool:
    return len(message) <= 300 and bool(_ASKS.search(message)) and not _NOT_ASKING.search(message)


def run_checkup() -> tuple[list[Finding], list[str]] | None:
    """None when this isn't Windows."""
    return judge(gather()) if sys.platform == "win32" else None


if __name__ == "__main__":      # python -m loji.checkup
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    result = run_checkup()
    print(render_checkup(*result) if result else "The checkup only works on Windows.")
