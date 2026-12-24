"""Grant-isolated Jenkins job tools and human approval workflow."""
import base64
import binascii
import hashlib
import hmac
import re
import secrets
import time
import xml.etree.ElementTree as ET
from urllib.parse import quote

from cryptography.fernet import InvalidToken
from flask import current_app, redirect, render_template, request, session
from sqlalchemy import exists, select, update
from sqlalchemy.orm import aliased

from jenkins import MAX_JOB_CONFIG, JenkinsError, JobOutcomeUnknown, job_path
from models import ConfigTransfer, Connection, JobAction, db, digest

CHUNK_BYTES = 8192
TRANSFER_TTL = 1200
ACTION_TTL = 600
HANDLE = re.compile(r"[A-Za-z0-9_-]{32}")
CHECKSUM = re.compile(r"[a-f0-9]{64}")
CREATE = "createFreestyleJob"
EMPTY_PROJECT = b"<project/>"
MUTATIONS = (CREATE, "enableJob", "disableJob", "renameJob", "moveJob", "deleteJob", "setJobConfig")


def descriptor(name, description, fields, required=(), read_only=False):
    return {
        "name": name, "description": description,
        "inputSchema": {"type": "object", "properties": {
            key: {"type": value} for key, value in fields.items()
        }, "required": list(required), "additionalProperties": False},
        "annotations": {"readOnlyHint": read_only, "destructiveHint": not read_only},
    }


TOOLS = [descriptor("getJobConfig", "Read complete Jenkins config.xml (sensitive). Start with job; continue with transfer and offset. Returns base64 bytes and a SHA-256 digest.",
                    {"job": "string", "transfer": "string", "offset": "integer"}, read_only=True),
         descriptor("setJobConfig", "Replace complete config.xml after human approval. Start with baseTransfer, size and sha256; upload via transfer, offset and dataBase64; prepare with transfer alone; resume with action.",
                    {"baseTransfer": "string", "size": "integer", "sha256": "string", "transfer": "string",
                     "offset": "integer", "dataBase64": "string", "action": "string"})]
TOOLS.append(descriptor(CREATE,
    "Create a Freestyle job at a new full job path after human approval. For empty jobs send job alone. "
    "For custom <project> XML start with job, size and sha256; upload via transfer, offset and dataBase64; "
    "prepare with transfer alone. Resume with action alone.",
    {"job": "string", "size": "integer", "sha256": "string", "transfer": "string",
     "offset": "integer", "dataBase64": "string", "action": "string"}))
for name, label, extra in (
    ("enableJob", "Enable a job", {}), ("disableJob", "Disable a job", {}),
    ("renameJob", "Rename a job within its parent", {"newName": "string"}),
    ("moveJob", "Move a job to an existing folder; use an empty folder for Jenkins root", {"folder": "string"}),
    ("deleteJob", "Permanently delete one job, its history and artifacts", {}),
):
    TOOLS.append(descriptor(name, label + ". Request with the full job path; resume only with the returned action ID after human approval.",
                            {"job": "string", "action": "string", **extra}))


def checksum(payload):
    return hashlib.sha256(payload).hexdigest()


def xml_shape(payload):
    """Validate UTF-8 XML without DTDs/entities and compute a value-free summary."""
    try:
        text = payload.decode("utf-8")
        if "<!DOCTYPE" in text or "\x00" in text:
            raise ValueError()
        root = ET.fromstring(payload, parser=ET.XMLParser(encoding="utf-8"))
        stack = [(iter([root]), 1)]
        while stack:
            siblings, depth = stack[-1]
            node = next(siblings, None)
            if node is None:
                stack.pop()
            elif depth > 256:
                raise ValueError()
            else:
                stack.append((iter(node), depth + 1))
        if any((part or "").strip() == "********" for part in root.itertext()):
            raise ValueError()
    except (UnicodeError, ET.ParseError, ValueError):
        raise JenkinsError("A complete, unredacted UTF-8 XML document without a DTD is required.") from None
    return root


def freestyle_xml(payload):
    root = xml_shape(payload)
    declaration = re.match(rb'^(?:\xef\xbb\xbf)?<\?xml\s+([^?]*)\?>', payload)
    if declaration:
        encoding = re.search(rb"""encoding\s*=\s*['"]([^'"]+)['"]""", declaration[1])
        if encoding and encoding[1].lower() != b"utf-8":
            raise JenkinsError("Freestyle XML must use UTF-8.")
    if root.tag != "project" or set(root.attrib) - {"plugin"}:
        raise JenkinsError("Expected a Freestyle project root without type overrides.")
    return root


def config_summary(before, after):
    old = xml_shape(before)
    new = xml_shape(after)
    if old.tag != new.tag:
        raise JenkinsError("A job configuration replacement cannot change the job type.")

    def sections(root):
        section_map = {}
        for child in root:
            section_map.setdefault(child.tag, []).append(ET.tostring(child))
        return section_map

    old_sections, new_sections = sections(old), sections(new)
    changed = {key for key in old_sections.keys() | new_sections.keys()
               if old_sections.get(key) != new_sections.get(key)}
    known = {"description", "definition", "disabled", "builders", "publishers", "properties", "scm", "triggers", "buildWrappers"}
    return {"sections": sorted(changed & known), "other_sections": len(changed - known),
            "root_changed": old.attrib != new.attrib or old.text != new.text}


def _cipher():
    return current_app.extensions["cipher"]


def _handle(value):
    if not isinstance(value, str) or not HANDLE.fullmatch(value):
        raise JenkinsError("A valid reference is required.")
    return digest(value)


def _transfer(connection, handle, kinds):
    transfer = db.session.get(ConfigTransfer, _handle(handle))
    if (not transfer or transfer.connection_id != connection.id or transfer.expires_at <= time.time()
            or transfer.kind not in kinds):
        raise JenkinsError("Config transfer was not found or expired.")
    return transfer


def _new_transfer(connection, kind, job, size, sha, base, payload=b""):
    now = int(time.time())
    if (ConfigTransfer.query.filter(ConfigTransfer.expires_at > now).count() >= 128
            or ConfigTransfer.query.filter_by(connection_id=connection.id).filter(ConfigTransfer.expires_at > now).count() >= 12):
        raise JenkinsError("Config transfer limit reached. Wait for an existing transfer to expire.")
    handle = secrets.token_urlsafe(24)
    transfer = ConfigTransfer(id=digest(handle), connection_id=connection.id, kind=kind, job=job,
                              expires_at=min(connection.expires_at, now + TRANSFER_TTL),
                              size=size, checksum=sha, base_revision=base, payload=_cipher().encrypt(payload),
                              offset=len(payload), sealed=kind not in ("upload", "create"))
    db.session.add(transfer)
    db.session.commit()
    return handle, transfer


def _download(connection, jenkins, token, args):
    if set(args) == {"job"}:
        job = args["job"]
        payload = jenkins.read_full_job_config(connection.username, token, job)
        xml_shape(payload)
        sha = checksum(payload)
        handle, transfer = _new_transfer(connection, "download", job, len(payload), sha, sha, payload)
        offset = 0
    elif set(args) == {"transfer", "offset"}:
        handle, offset = args["transfer"], args["offset"]
        transfer = _transfer(connection, handle, ("download", "backup"))
        if type(offset) is not int or not 0 <= offset < transfer.size:
            raise JenkinsError("Invalid config offset.")
        jenkins.verify_full_job_config_access(connection.username, token, transfer.job)
        payload = _cipher().decrypt(transfer.payload)
    else:
        raise JenkinsError("Provide a job to start, or a transfer reference and offset to continue.")
    chunk = payload[offset:offset + CHUNK_BYTES]
    end = offset + len(chunk)
    return {"transfer": handle, "job": transfer.job, "offset": offset,
            "nextOffset": end if end < transfer.size else None, "size": transfer.size,
            "sha256": transfer.checksum, "dataBase64": base64.b64encode(chunk).decode()}


def _start_upload(connection, kind, job, args, base=""):
    size, sha = args["size"], args["sha256"]
    if (type(size) is not int or not 1 <= size <= MAX_JOB_CONFIG
            or not isinstance(sha, str) or not CHECKSUM.fullmatch(sha)):
        raise JenkinsError("Valid config size and SHA-256 are required.")
    handle, _ = _new_transfer(connection, kind, job, size, sha, base)
    return {"transfer": handle, "nextOffset": 0, "maxChunkBytes": CHUNK_BYTES}


def _upload_chunk(connection, args, kind):
    handle, offset, encoded = args["transfer"], args["offset"], args["dataBase64"]
    transfer = _transfer(connection, handle, (kind,))
    if (type(offset) is not int or offset != transfer.offset or transfer.sealed
            or not isinstance(encoded, str) or len(encoded) > 4 * ((CHUNK_BYTES + 2) // 3)):
        raise JenkinsError("Config chunk size or offset is invalid.")
    try:
        chunk = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        raise JenkinsError("Config chunk is not valid base64.") from None
    end = offset + len(chunk)
    if not 1 <= len(chunk) <= CHUNK_BYTES or end > transfer.size:
        raise JenkinsError("Config chunk size or offset is invalid.")
    payload = _cipher().decrypt(transfer.payload) + chunk
    if end == transfer.size:
        if not hmac.compare_digest(checksum(payload), transfer.checksum):
            raise JenkinsError("Config checksum does not match.")
        if kind == "create":
            freestyle_xml(payload)
        else:
            xml_shape(payload)
    updated = db.session.execute(update(ConfigTransfer).where(
        ConfigTransfer.id == transfer.id, ConfigTransfer.offset == offset, ConfigTransfer.sealed.is_(False),
        ConfigTransfer.expires_at > time.time(),
    ).values(offset=end, payload=_cipher().encrypt(payload), sealed=end == transfer.size)).rowcount
    db.session.commit()
    if not updated:
        raise JenkinsError("Config transfer changed; check the current offset.")
    return {"transfer": handle, "nextOffset": end, "complete": end == transfer.size}


def _creation_transfer(connection, args):
    if set(args) == {"transfer"}:
        transfer = _transfer(connection, args["transfer"], ("create",))
        if not transfer.sealed:
            raise JenkinsError("Upload the entire configuration first.")
        return transfer
    if set(args) != {"job"}:
        raise JenkinsError("Provide job alone for an empty job or upload a complete Freestyle config.")
    job_path(args["job"])
    _, transfer = _new_transfer(connection, "empty", args["job"], len(EMPTY_PROJECT),
                                checksum(EMPTY_PROJECT), "", EMPTY_PROJECT)
    return transfer


def _creation_payload(transfer):
    try:
        payload = _cipher().decrypt(transfer.payload)
    except InvalidToken:
        raise JenkinsError("Freestyle config failed its integrity check.") from None
    if (len(payload) != transfer.size or checksum(payload) != transfer.checksum
            or (transfer.kind == "empty" and payload != EMPTY_PROJECT)):
        raise JenkinsError("Freestyle config failed its integrity check.")
    freestyle_xml(payload)
    return payload


def _approval(connection, name, job, destination, transfer, review):
    now = int(time.time())
    if JobAction.query.filter_by(connection_id=connection.id).filter(JobAction.expires_at > now).count() >= 32:
        raise JenkinsError("Too many recent job actions. Wait for an existing action to expire.")
    handle = secrets.token_urlsafe(24)
    expires = min(connection.expires_at, now + ACTION_TTL, transfer.expires_at if transfer else connection.expires_at)
    db.session.add(JobAction(id=digest(handle), connection_id=connection.id, tool=name, job=job,
                             destination=destination, transfer_id=transfer.id if transfer else None,
                             review=review, expires_at=expires))
    db.session.commit()
    url = current_app.config["ISSUER"] + "/job-approval/" + handle
    return {"status": "approval_required", "action": handle, "approvalUrl": url,
            "operation": name, "job": job, "destination": destination}


def _execute(connection, jenkins, token, name, handle):
    action = db.session.get(JobAction, _handle(handle))
    now = int(time.time())
    if not action or action.connection_id != connection.id or action.tool != name or action.expires_at <= now:
        raise JenkinsError("Job action was not found or expired.")
    if action.status != "approved":
        return action.result or {"status": action.status, "action": handle}
    other = aliased(JobAction)
    acquired = db.session.execute(update(JobAction).where(
        JobAction.id == action.id, JobAction.status == "approved", JobAction.expires_at > now,
        ~exists(select(1).select_from(other).where(other.job == action.job, other.status == "executing")),
    ).values(status="executing")).rowcount
    db.session.commit()
    if not acquired:
        return {"status": "busy", "action": handle}
    backup = None
    try:
        if not connection.is_active() or action.expires_at <= time.time():
            raise JenkinsError("Job action or OAuth grant expired.")
        result = {"status": "succeeded", "job": action.destination or action.job}
        if name == CREATE:
            transfer = db.session.get(ConfigTransfer, action.transfer_id)
            review = action.review or {}
            if (not transfer or not transfer.sealed or transfer.kind not in ("empty", "create")
                    or transfer.connection_id != connection.id or transfer.job != action.job
                    or transfer.expires_at <= time.time() or transfer.kind != review.get("mode")
                    or transfer.size != review.get("size") or transfer.checksum != review.get("sha256")):
                raise JenkinsError("Freestyle config expired or no longer matches the approval.")
            payload = _creation_payload(transfer)
            jenkins.create_job(connection.username, token, action.job, payload)
        elif name == "setJobConfig":
            transfer = db.session.get(ConfigTransfer, action.transfer_id)
            if (not transfer or transfer.kind != "upload" or not transfer.sealed
                    or transfer.connection_id != connection.id or transfer.job != action.job
                    or transfer.expires_at <= time.time()):
                raise JenkinsError("Approved config transfer expired.")
            review = action.review or {}
            if (transfer.checksum != review.get("replacement") or transfer.base_revision != review.get("base")
                    or transfer.size != review.get("size")):
                raise JenkinsError("Approved config no longer matches the reviewed replacement.")
            previous = jenkins.read_full_job_config(connection.username, token, action.job)
            previous_sha = checksum(previous)
            if previous_sha != transfer.base_revision:
                raise JenkinsError("Job config changed after review. Read it again and request new approval.")
            payload = _cipher().decrypt(transfer.payload)
            if len(payload) != transfer.size or checksum(payload) != transfer.checksum:
                raise JenkinsError("Approved config failed its integrity check.")
            xml_shape(payload)
            backup, _ = _new_transfer(connection, "backup", action.job, len(previous), previous_sha, transfer.checksum, previous)
            # Recheck after saving the backup so a concurrent edit during backup is noticed.
            if checksum(jenkins.read_full_job_config(connection.username, token, action.job)) != previous_sha:
                raise JenkinsError("Job config changed after review. Read it again and request new approval.")
            if not connection.is_active() or action.expires_at <= time.time():
                raise JenkinsError("Job action or OAuth grant expired.")
            jenkins.replace_job_config(connection.username, token, action.job, payload)
            result["backupTransfer"] = backup
        else:
            jenkins.change_job(connection.username, token, name, action.job, action.destination)
    except JobOutcomeUnknown as error:
        result = {"status": "uncertain", "message": str(error)}
        if backup:
            result["backupTransfer"] = backup
    except JenkinsError as error:
        result = {"status": "failed", "message": str(error)}
    action.status = result["status"]
    action.result = result
    db.session.commit()
    return result


def call_tool(connection, token, name, args):
    if not isinstance(args, dict):
        raise JenkinsError("An arguments object is required.")
    jenkins = current_app.extensions["jenkins"]
    if name == "getJobConfig":
        return _download(connection, jenkins, token, args)
    if name not in MUTATIONS:
        raise JenkinsError("Unknown job tool.")
    if set(args) == {"action"}:
        return _execute(connection, jenkins, token, name, args["action"])
    if name in (CREATE, "setJobConfig") and set(args) == {"transfer", "offset", "dataBase64"}:
        return _upload_chunk(connection, args, "create" if name == CREATE else "upload")
    if name == CREATE:
        if set(args) == {"job", "size", "sha256"}:
            job_path(args["job"])
            return _start_upload(connection, "create", args["job"], args)
        transfer = _creation_transfer(connection, args)
        jenkins.check_destination(connection.username, token, transfer.job)
        review = config_summary(EMPTY_PROJECT, _creation_payload(transfer))
        review.update(mode=transfer.kind, sha256=transfer.checksum, size=transfer.size)
        return _approval(connection, name, transfer.job, None, transfer, review)
    if name == "setJobConfig":
        if set(args) == {"baseTransfer", "size", "sha256"}:
            base = _transfer(connection, args["baseTransfer"], ("download", "backup"))
            jenkins.verify_full_job_config_access(connection.username, token, base.job)
            return _start_upload(connection, "upload", base.job, args, base.base_revision)
        if set(args) != {"transfer"}:
            raise JenkinsError("Provide baseTransfer/size/sha256, transfer/offset/dataBase64, or the finished transfer.")
        transfer = _transfer(connection, args["transfer"], ("upload",))
        if not transfer.sealed:
            raise JenkinsError("Upload the entire replacement first.")
        old = jenkins.read_full_job_config(connection.username, token, transfer.job)
        if checksum(old) != transfer.base_revision:
            raise JenkinsError("Job config changed. Read a new baseline before requesting approval.")
        new = _cipher().decrypt(transfer.payload)
        review = config_summary(old, new)
        review.update(base=transfer.base_revision, replacement=transfer.checksum, size=transfer.size)
        return _approval(connection, name, transfer.job, None, transfer, review)
    field = {"renameJob": "newName", "moveJob": "folder"}.get(name)
    if set(args) != ({"job", field} if field else {"job"}):
        raise JenkinsError("Provide the exact job path and required destination, or an action to resume.")
    job = args["job"]
    job_path(job)
    destination = None
    if name == "renameJob":
        new_name = args["newName"]
        if not isinstance(new_name, str) or "/" in new_name:
            raise JenkinsError("New name must be one job name, not a path.")
        job_path(new_name)
        parent = job.rpartition("/")[0]
        destination = parent + "/" + new_name if parent else new_name
    if name == "moveJob":
        folder = args["folder"]
        if folder != "":
            job_path(folder)
        name_only = job.rpartition("/")[2]
        destination = folder + "/" + name_only if folder else name_only
    if destination == job:
        raise JenkinsError("The destination is already the current path.")
    jenkins.check_job_action(connection.username, token, name, job, destination)
    return _approval(connection, name, job, destination, None, None)


def approval_page(handle):
    if not HANDLE.fullmatch(handle):
        return render_template("error.html", message="Job action was not found or expired."), 404
    action = db.session.get(JobAction, digest(handle))
    connection = db.session.get(Connection, action.connection_id) if action else None
    if (not action or action.status != "pending" or action.expires_at <= time.time()
            or not connection or not connection.is_active()):
        return render_template("error.html", message="Job action was not found or expired."), 404
    upstream = current_app.extensions["jenkins"]
    with upstream.browser_session(request.headers.get("Cookie", "")) as browser:
        user = upstream.identity(browser)
    if not user and request.method == "GET":
        origin = current_app.config["PUBLIC_ORIGIN"].rstrip("/")
        return redirect(origin + "/login?from=" + quote(request.path, safe=""))
    if user != connection.username:
        return render_template("error.html", message="Sign in as the Jenkins user who requested this action."), 403
    if request.method == "GET":
        csrf = secrets.token_urlsafe(24)
        session["job_approval"] = {"action": action.id, "nonce": csrf}
        return render_template("job-approval.html", action=action, username=user, csrf=csrf)
    pending = session.pop("job_approval", {})
    if (pending.get("action") != action.id or
            not hmac.compare_digest(pending.get("nonce", ""), request.form.get("csrf", ""))):
        return render_template("error.html", message="Approval expired. Reopen the approval page."), 400
    decision = request.form.get("decision")
    if decision not in {"approve", "deny"} or (decision == "approve" and action.tool == "deleteJob"
                                                 and request.form.get("confirm_path") != action.job):
        return render_template("error.html", message="Approval did not match the requested job action."), 400
    status = "approved" if decision == "approve" else "denied"
    updated = db.session.execute(update(JobAction).where(
        JobAction.id == action.id, JobAction.status == "pending", JobAction.expires_at > time.time(),
        exists(select(1).select_from(Connection).where(Connection.id == action.connection_id,
               Connection.revoked.is_(False), Connection.expires_at > time.time())),
    ).values(status=status)).rowcount
    db.session.commit()
    if not updated:
        return render_template("error.html", message="Job action was not found or expired."), 404
    return render_template("job-approval.html", status=status)
