"""Jenkins identity checks and per-user API-token lifecycle."""
import json
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urljoin, urlsplit

import requests


class JenkinsError(Exception):
    pass


class JobNotFound(JenkinsError):
    pass


class JobOutcomeUnknown(JenkinsError):
    pass


# These item types use the reviewed core Job/configure.jelly form.
CONFIG_PERMISSION_VERSION = "2.580.2"
CONFIG_JOB_CLASSES = (
    "hudson.model.FreeStyleProject",
    "org.jenkinsci.plugins.workflow.job.WorkflowJob",
)
FOLDER_CLASS = "com.cloudbees.hudson.plugins.folder.Folder"
MAX_JOB_CONFIG = 2 * 1024 * 1024
MAX_CONFIG_PAGE = 8 * 1024 * 1024


def job_path(full_name):
    if not isinstance(full_name, str) or not 1 <= len(full_name) <= 1024:
        raise JenkinsError("An exact job path is required.")
    parts = full_name.split("/")
    for part in parts:
        if (not part or part in {".", ".."} or part != part.strip()
                or "\\" in part or "%" in part
                or any(ord(c) < 32 or ord(c) == 127 for c in part)):
            raise JenkinsError("An exact job path is required.")
    try:
        return "".join("/job/" + quote(part, safe="") for part in parts)
    except UnicodeError:
        raise JenkinsError("An exact job path is required.") from None


class JobConfigureForm(HTMLParser):
    """Recognize the writable config form, not translated text or a 200."""

    def __init__(self):
        super().__init__()
        self.open_form = False
        self.config_form = False
        self.seen = 0
        self.apply_marker = False
        self.apply_button = False
        self.verified = False
        self.ambiguous = False

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "form":
            if self.open_form:
                self.ambiguous = True
            self.open_form = True
            self.config_form = (values.get("name") == "config"
                                and (values.get("method") or "").lower() == "post"
                                and values.get("action") == "configSubmit")
            if self.config_form:
                self.seen += 1
                self.apply_marker = self.apply_button = False
        if not self.config_form:
            return
        if len(values) != len(attrs):
            self.ambiguous = True
        if tag == "input" and values.get("type") == "hidden" and values.get("name") == "core:apply":
            self.apply_marker = True
        if (tag == "button" and values.get("name") == "Apply" and values.get("type") == "button"
                and "disabled" not in values and "apply-button" in (values.get("class") or "").split()):
            self.apply_button = True

    def handle_endtag(self, tag):
        if tag == "form":
            if self.config_form:
                self.verified = self.apply_marker and self.apply_button
            self.config_form = self.open_form = False

    def can_configure(self):
        return self.seen == 1 and self.verified and not self.ambiguous and not self.open_form


class Jenkins:
    def __init__(self, internal_url, public_url):
        self.internal_url = internal_url.rstrip("/")
        self.headers = {
            "Host": urlsplit(public_url).netloc,
            "X-Forwarded-Proto": "https",
        }

    def browser_session(self, cookie):
        session = requests.Session()
        session.trust_env = False
        session.headers.update(self.headers)
        # Do not forward the gateway's own signed consent cookie.
        session.headers["Cookie"] = "; ".join(
            item.strip() for item in cookie.split(";")
            if item.strip().startswith("JSESSIONID")
        )
        return session

    def identity(self, session):
        try:
            response = session.get(
                self.internal_url + "/whoAmI/api/json", timeout=10, allow_redirects=False
            )
            if response.status_code != 200:
                return None
            identity = response.json()
            if identity.get("authenticated") and identity.get("name") != "anonymous":
                return identity["name"]
        except (requests.RequestException, ValueError):
            raise JenkinsError("Jenkins identity service is unavailable.") from None
        return None

    def create_token(self, session, username, name):
        try:
            crumb_response = session.get(
                self.internal_url + "/crumbIssuer/api/json", timeout=10, allow_redirects=False
            )
            crumb_response.raise_for_status()
            crumb = crumb_response.json()
            response = session.post(
                self.internal_url + "/user/" + quote(username, safe="")
                + "/descriptorByName/jenkins.security.ApiTokenProperty/generateNewToken",
                headers={crumb["crumbRequestField"]: crumb["crumb"]},
                data={"newTokenName": name}, timeout=10, allow_redirects=False,
            )
            response.raise_for_status()
            payload = response.json()
            if payload.get("status") != "ok":
                raise ValueError()
            return payload["data"]["tokenValue"], payload["data"]["tokenUuid"]
        except (requests.RequestException, ValueError, KeyError):
            raise JenkinsError("Jenkins could not create your API token. Sign in again and retry.") from None

    def revoke_token(self, username, token, token_uuid):
        try:
            response = requests.post(
                self.internal_url + "/user/" + quote(username, safe="")
                + "/descriptorByName/jenkins.security.ApiTokenProperty/revoke",
                headers=self.headers, auth=(username, token),
                data={"tokenUuid": token_uuid}, timeout=10, allow_redirects=False,
            )
            # Invalid credentials mean the upstream token is already unusable.
            return response.status_code in (200, 401)
        except requests.RequestException:
            return False

    def _job_read(self, username, token, path, content_type, limit, params=None):
        try:
            with requests.Session() as session:
                session.trust_env = False
                with session.get(
                    self.internal_url + path, headers={**self.headers, "Accept": content_type},
                    auth=(username, token), params=params, timeout=(5, 12),
                    allow_redirects=False, stream=True,
                ) as response:
                    if response.status_code in (401, 403):
                        raise JenkinsError("Jenkins denied access to the requested job.")
                    if response.status_code == 404:
                        raise JobNotFound("Jenkins job was not found or is not visible.")
                    if (response.status_code != 200 or
                            response.headers.get("Content-Type", "").split(";", 1)[0].lower() != content_type):
                        raise JenkinsError("Jenkins did not return the expected job response.")
                    body = bytearray()
                    for chunk in response.iter_content(chunk_size=8192):
                        if len(body) + len(chunk) > limit:
                            raise JenkinsError("Jenkins job response exceeded the size limit.")
                        body.extend(chunk)
                    return bytes(body), response.headers.get("X-Jenkins")
        except requests.RequestException:
            raise JenkinsError("Jenkins job request failed.") from None

    def _check_job_configure(self, username, token, path):
        page, version = self._job_read(username, token, path + "/configure", "text/html", MAX_CONFIG_PAGE)
        if version != CONFIG_PERMISSION_VERSION:
            raise JenkinsError("Cannot verify Job/Configure for this Jenkins version.")
        form = JobConfigureForm()
        try:
            form.feed(page.decode("utf-8"))
            form.close()
        except (UnicodeError, ValueError):
            raise JenkinsError("Cannot verify Job/Configure for this job.") from None
        if not form.can_configure():
            raise JenkinsError("Cannot verify Job/Configure for this job.")

    def _item_class(self, username, token, full_name):
        data, _ = self._job_read(username, token, job_path(full_name) + "/api/json", "application/json", 16384,
                                 params={"tree": "fullName"})
        try:
            metadata = json.loads(data)
        except (UnicodeError, ValueError):
            raise JenkinsError("Jenkins did not return valid job metadata.") from None
        if not isinstance(metadata, dict) or metadata.get("fullName") != full_name:
            raise JenkinsError("Jenkins did not return the requested item.")
        return metadata.get("_class")

    def check_supported_job(self, username, token, full_name):
        if self._item_class(username, token, full_name) not in CONFIG_JOB_CLASSES:
            raise JenkinsError("This operation is not supported for this Jenkins item type.")

    def verify_full_job_config_access(self, username, token, full_name):
        self.check_supported_job(username, token, full_name)
        self._check_job_configure(username, token, job_path(full_name))

    def read_full_job_config(self, username, token, full_name):
        path = job_path(full_name)
        self.verify_full_job_config_access(username, token, full_name)
        xml, version = self._job_read(username, token, path + "/config.xml", "application/xml", MAX_JOB_CONFIG)
        # Core ExtendedReadSecretRedaction uses this marker. Treat it as ambiguous
        # even if the permission checks succeed (an actual value might match it).
        if version != CONFIG_PERMISSION_VERSION or not xml or b">********<" in xml:
            raise JenkinsError("Cannot verify that Jenkins returned the full job config.")
        # Recheck after the XML read to catch permission changes during retrieval.
        self._check_job_configure(username, token, path)
        return xml

    def check_job_action(self, username, token, tool, job, destination=None):
        self.check_supported_job(username, token, job)
        if tool not in {"renameJob", "moveJob"}:
            return
        self.check_destination(username, token, destination, check_parent=tool == "moveJob")

    def check_destination(self, username, token, destination, *, check_parent=True):
        job_path(destination)
        folder = destination.rpartition("/")[0]
        if check_parent and folder and self._item_class(username, token, folder) != FOLDER_CLASS:
            raise JenkinsError("The destination must be an existing Jenkins folder or the root.")
        try:
            self._item_class(username, token, destination)
        except JobNotFound:
            return  # Jenkins still enforces collisions, including jobs hidden from this user.
        raise JenkinsError("A Jenkins item already exists at the destination.")

    def _job_post(self, username, token, path, *, params=None, xml=None, redirect_to=None):
        headers = dict(self.headers)
        if xml is not None:
            headers["Content-Type"] = "application/xml; charset=UTF-8"
        try:
            with requests.Session() as session:
                session.trust_env = False
                with session.post(self.internal_url + path, headers=headers, auth=(username, token),
                                  params=params, data=xml, timeout=(5, 30),
                                  allow_redirects=False, stream=True) as response:
                    status = response.status_code
                    if status in (401, 403):
                        raise JenkinsError("Jenkins denied permission for this operation.")
                    if status in (404, 405):
                        raise JenkinsError("This native Jenkins operation is not available for the job.")
                    if status in (400, 409, 422):
                        raise JenkinsError("Jenkins rejected the requested job change.")
                    if xml is not None and status in (200, 204):
                        return
                    if redirect_to is not None and status in (302, 303):
                        location = response.headers.get("Location")
                        origin = "https://" + self.headers["Host"]
                        if location:
                            target = urlsplit(urljoin(origin + path, location))
                            origins = (urlsplit(origin), urlsplit(self.internal_url))
                            if (any((target.scheme, target.netloc) == (o.scheme, o.netloc) for o in origins)
                                    and unquote(target.path).rstrip("/") == unquote(redirect_to).rstrip("/")
                                    and not target.query and not target.fragment):
                                return
                    raise JobOutcomeUnknown("Jenkins did not confirm the outcome. Check the job before retrying.")
        except (requests.RequestException, ValueError):
            raise JobOutcomeUnknown("Jenkins did not confirm the outcome. Check the job before retrying.") from None

    def create_job(self, username, token, job, xml):
        self.check_destination(username, token, job)
        parent, _, name = job.rpartition("/")
        path = job_path(parent) if parent else ""
        self._job_post(username, token, path + "/createItem", params={"name": name}, xml=xml)

    def replace_job_config(self, username, token, job, xml):
        self._job_post(username, token, job_path(job) + "/config.xml", xml=xml)

    def change_job(self, username, token, tool, job, destination=None):
        self.check_job_action(username, token, tool, job, destination)
        path = job_path(job)
        if tool == "renameJob":
            self._job_post(username, token, path + "/confirmRename", redirect_to=job_path(destination),
                           params={"newName": destination.rpartition("/")[2]})
        elif tool == "moveJob":
            self._job_post(username, token, path + "/move/move", redirect_to=job_path(destination),
                           params={"destination": "/" + destination.rpartition("/")[0]})
        elif tool == "deleteJob":
            folder = job.rpartition("/")[0]
            self._job_post(username, token, path + "/doDelete", redirect_to=job_path(folder) if folder else "/")
        elif tool in {"enableJob", "disableJob"}:
            self._job_post(username, token, path + ("/enable" if tool == "enableJob" else "/disable"),
                           redirect_to=path)
        else:
            raise JenkinsError("Unknown job operation.")

    def proxy(self, username, token, method, headers, body):
        upstream_headers = dict(self.headers)
        upstream_headers.update(headers)
        return requests.request(
            method, self.internal_url + "/mcp-server/mcp", headers=upstream_headers,
            auth=(username, token), data=body, stream=True, timeout=(10, 300),
            allow_redirects=False,
        )
