"""API client for communicating with AutumnWeb API."""

import json
import time
import requests
from datetime import datetime, timedelta, timezone
from json import JSONDecodeError
from typing import Optional, Dict, List, Any, Tuple, BinaryIO
from urllib.parse import urlparse
from uuid import uuid4
from .config import get_api_key, get_base_url, get_wake_retry, get_wake_timeout_seconds
from .errors import AutumnError
from .utils.console import console


_UNSET = object()


class APIError(AutumnError):
    """Exception raised for API errors."""

    def __init__(
        self,
        message: str,
        *,
        code: Optional[str] = None,
        details: Any = None,
    ):
        super().__init__(message)
        self.code = code
        self.details = details


class APIClient:
    """Client for AutumnWeb API."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        quiet: bool = False,
        wake_retry: Optional[bool] = None,
        session: Optional[requests.Session] = None,
    ):
        self.api_key = api_key or get_api_key()
        configured_base_url = base_url if base_url is not None else get_base_url()
        if not isinstance(configured_base_url, str):
            raise APIError(
                "Invalid base URL in configuration. Set an http:// or https:// URL "
                "with 'autumn auth setup'."
            )
        self.base_url = configured_base_url.strip().rstrip("/")
        parsed_base_url = urlparse(self.base_url)
        if parsed_base_url.scheme not in ("http", "https") or not parsed_base_url.netloc:
            raise APIError(
                f"Invalid base URL '{self.base_url}'. Include http:// or https:// "
                "and a host."
            )
        self.quiet = quiet
        # Reuse TCP/TLS connections across the several API calls that many CLI
        # commands make. Tests and embedding callers may inject their own
        # session-compatible transport.
        self._session = session if session is not None else requests.Session()
        # None -> defer to config; False forces fast-fail (for opportunistic
        # background checks that must never block on a sleeping server).
        self._wake_retry_override = wake_retry
        self._server_awake = False
        self._project_id_cache: Dict[str, Tuple[float, int]] = {}
        self._subproject_id_cache: Dict[
            int, Tuple[float, List[Dict[str, Any]]]
        ] = {}
        # Headers of the most recent successful JSON request; searches read
        # X-Autumn-Related from here to learn whether related matches ran.
        self.last_response_headers: Dict[str, str] = {}

        # Only support a simple TLS verify toggle.
        # Safe-by-default: verify=True unless explicitly configured insecure.
        self._verify: bool = True
        try:
            from .config import get_insecure

            self._verify = not bool(get_insecure())
        except (ImportError, ValueError, TypeError):
            self._verify = True

        # If we're explicitly running insecure, hide urllib3's noisy warning.
        # We'll surface a single, friendlier message in `autumn auth` commands instead.
        if self._verify is False:
            try:
                import warnings

                from urllib3.exceptions import InsecureRequestWarning

                warnings.simplefilter("ignore", InsecureRequestWarning)
            except ImportError:
                pass

        if not self.api_key:
            raise APIError("API key not configured. Run 'autumn auth setup' first.")

    def _headers(self) -> Dict[str, str]:
        """Get request headers with authentication."""
        return {
            "Authorization": f"Token {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    @staticmethod
    def _error_detail(data: Any, fallback: str) -> str:
        """Turn common API error payload shapes into one readable sentence."""
        if isinstance(data, str):
            return data.strip() or fallback
        if isinstance(data, (list, tuple)):
            details = [APIClient._error_detail(item, "") for item in data]
            return "; ".join(detail for detail in details if detail) or fallback
        if isinstance(data, dict):
            for key in ("detail", "message", "error", "non_field_errors"):
                if key in data:
                    detail = APIClient._error_detail(data[key], "")
                    if detail:
                        return detail
            details = []
            for key, value in data.items():
                detail = APIClient._error_detail(value, "")
                if detail:
                    details.append(f"{key}: {detail}")
            return "; ".join(details) or fallback
        if data is not None:
            return str(data)
        return fallback

    @staticmethod
    def _network_error(
        error: requests.exceptions.RequestException, url: str
    ) -> APIError:
        """Convert requests' verbose transport exceptions into a CLI-safe error."""
        host = None
        try:
            from urllib.parse import urlparse

            host = urlparse(url).hostname
        except (ValueError, AttributeError):
            pass

        if isinstance(
            error,
            (
                requests.exceptions.InvalidURL,
                requests.exceptions.MissingSchema,
                requests.exceptions.URLRequired,
            ),
        ):
            hint = "Invalid base URL"
        elif APIClient._is_dns_error(error):
            hint = "DNS lookup failed"
        elif isinstance(error, requests.exceptions.Timeout):
            hint = "Request timed out"
        else:
            hint = "Network error"

        host_part = f" (host={host})" if host else ""
        return APIError(
            f"{hint}{host_part}. Check your internet connection and base_url "
            f"(autumn auth status). Details: {error}"
        )

    @staticmethod
    def _is_dns_error(error: requests.exceptions.ConnectionError) -> bool:
        """Return whether a connection error is specifically DNS resolution."""
        message = str(error)
        return "getaddrinfo failed" in message or "NameResolutionError" in message

    def _is_wake_trigger(
        self,
        method: str,
        *,
        retry_safe: bool = False,
        response: Optional[requests.Response] = None,
        error: Optional[requests.exceptions.RequestException] = None,
    ) -> bool:
        """Return whether this failure is consistent with a sleeping server."""
        if response is not None:
            return response.status_code in (502, 503, 504)
        if isinstance(error, requests.exceptions.ConnectionError):
            return not self._is_dns_error(error)
        if isinstance(error, requests.exceptions.ConnectTimeout):
            return True
        retry_eligible = method.upper() in ("GET", "HEAD") or retry_safe
        return isinstance(error, requests.exceptions.ReadTimeout) and retry_eligible

    def _wake_server(self) -> bool:
        """Poll the unauthenticated health endpoint until the server is ready."""
        if not self.quiet:
            console.print(
                "[autumn.warn]Server appears to be asleep (free instance). "
                "Waking it up - this usually takes about a minute...[/]"
            )

        deadline = time.monotonic() + get_wake_timeout_seconds()
        delays = (3, 5, 8, 10)
        attempt = 0
        health_url = f"{self.base_url}/healthz/"

        while True:
            try:
                response = self._session.get(
                    health_url, timeout=10, verify=self._verify
                )
                if response.status_code == 200:
                    self._server_awake = True
                    if not self.quiet:
                        console.print("[autumn.ok]Server is up - retrying...[/]")
                    return True
            except requests.exceptions.RequestException:
                pass

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            delay = delays[min(attempt, len(delays) - 1)]
            time.sleep(min(delay, remaining))
            attempt += 1

    def _wake_retry_enabled(self) -> bool:
        if self._wake_retry_override is not None:
            return self._wake_retry_override
        return get_wake_retry()

    def _ensure_server_awake(self) -> None:
        """Confirm the server is awake before sending a mutation."""
        if self._server_awake:
            return

        health_url = f"{self.base_url}/healthz/"
        try:
            response = self._session.get(health_url, timeout=5, verify=self._verify)
            if response.status_code == 200:
                self._server_awake = True
                return
        except requests.exceptions.RequestException:
            pass

        if self._wake_server():
            self._server_awake = True
            return

        raise APIError(
            "Server did not wake up in time. Try again in a minute, or check "
            f"{self.base_url}."
        )

    @staticmethod
    def _uncertain_mutation_error() -> APIError:
        return APIError(
            "The server was unreachable while processing this command. It may or "
            "may not have been applied - check with 'autumn status' or 'autumn log' "
            "before re-running."
        )

    def _http(
        self, method: str, url: str, *, retry_safe: bool = False, **kwargs: Any
    ) -> requests.Response:
        """Send one API request, waking a sleeping hosted server when needed."""
        method = method.upper()
        wake_retry_enabled = self._wake_retry_enabled()
        retry_eligible = method in ("GET", "HEAD") or retry_safe

        if wake_retry_enabled and method not in ("GET", "HEAD"):
            self._ensure_server_awake()

        try:
            response = self._session.request(method=method, url=url, **kwargs)
        except requests.exceptions.RequestException as error:
            if not wake_retry_enabled or not self._is_wake_trigger(
                method, retry_safe=retry_safe, error=error
            ):
                raise self._network_error(error, url) from None
            if not retry_eligible:
                raise self._uncertain_mutation_error()
            response = None

        if response is not None:
            if response.status_code < 400:
                self._server_awake = True
            if not self._is_wake_trigger(
                method, retry_safe=retry_safe, response=response
            ) or not wake_retry_enabled:
                return response
            if not retry_eligible:
                raise self._uncertain_mutation_error()

            if kwargs.get("stream"):
                response.close()

        if not self._wake_server():
            raise APIError(
                "Server did not wake up in time. Try again in a minute, or check "
                f"{self.base_url}."
            )

        try:
            retry_response = self._session.request(
                method=method, url=url, **kwargs
            )
        except requests.exceptions.RequestException as error:
            if self._is_wake_trigger(method, retry_safe=retry_safe, error=error):
                raise APIError(
                    "Server did not wake up in time. Try again in a minute, or check "
                    f"{self.base_url}."
                )
            raise self._network_error(error, url) from None

        if retry_response.status_code < 400:
            self._server_awake = True
        if self._is_wake_trigger(
            method, retry_safe=retry_safe, response=retry_response
        ):
            if kwargs.get("stream"):
                retry_response.close()
            raise APIError(
                "Server did not wake up in time. Try again in a minute, or check "
                f"{self.base_url}."
            )
        return retry_response

    def _request(
        self,
        method: str,
        endpoint: str,
        params: Optional[Dict[str, Any]] = None,
        json: Optional[Dict[str, Any]] = None,
        retry_safe: bool = False,
        headers: Optional[Dict[str, str]] = None,
        download: Optional[BinaryIO] = None,
    ) -> Dict[str, Any]:
        """Make HTTP request to API."""
        url = f"{self.base_url}{endpoint}"
        request_headers = self._headers()
        if headers:
            request_headers.update(headers)

        response = None
        try:
            response = self._http(
                method,
                url,
                retry_safe=retry_safe,
                headers=request_headers,
                params=params,
                json=json,
                timeout=30 if download is None else 300,
                verify=self._verify,
                **({"stream": True} if download is not None else {}),
            )
            response.raise_for_status()
            self.last_response_headers = dict(getattr(response, "headers", None) or {})
            if download is not None:
                content_type = response.headers.get("Content-Type", "").partition(";")[0].strip().lower()
                if content_type != "application/zip":
                    raise APIError("AutumnWeb did not return a ZIP archive.")
                for chunk in response.iter_content(chunk_size=128 * 1024):
                    download.write(chunk)
                return {}
            if endpoint.startswith("/api/v2/") and (
                response.status_code == 204 or not response.content
            ):
                return {}
            try:
                return response.json()
            except (JSONDecodeError, ValueError):
                raise APIError(
                    "Invalid response from server: expected JSON data."
                ) from None
        except requests.exceptions.HTTPError as e:
            if endpoint.startswith("/api/v2/"):
                error_data = {}
                try:
                    error_data = response.json() if response is not None else {}
                except (JSONDecodeError, ValueError):
                    pass
                error_envelope = (
                    error_data.get("error") if isinstance(error_data, dict) else None
                )
                if isinstance(error_envelope, dict):
                    code = error_envelope.get("code")
                    message = error_envelope.get("message") or str(e)
                    if code == "version_conflict":
                        subject = (
                            "commitment"
                            if endpoint.startswith("/api/v2/commitments/")
                            else "timer"
                        )
                        raise APIError(
                            f"The {subject} changed on the server (someone else edited it?). "
                            "Re-run the command.",
                            code=code,
                            details=error_envelope.get("details"),
                        )
                    if code == "restart_required" and endpoint.startswith(
                        "/api/v2/commitments/"
                    ):
                        raise APIError(
                            "This field requires restarting the commitment. Use "
                            "'autumn commitments restart'."
                        )
                    details = error_envelope.get("details")
                    if isinstance(details, dict) and details:
                        message = f"{message} {self._format_error_details(details)}"
                    raise APIError(message, code=code, details=details)

            if response is not None and response.status_code == 401:
                raise APIError("Authentication failed. Check your API key.")
            try:
                error_data = response.json() if response is not None else {}
                error_msg = self._error_detail(error_data, str(e))
                raise APIError(f"API error: {error_msg}")
            except APIError:
                raise
            except (JSONDecodeError, ValueError, KeyError):
                raise APIError(f"API error: {e}")
        except requests.exceptions.RequestException as e:
            raise self._network_error(e, url) from None
        finally:
            if download is not None and response is not None:
                response.close()

    def download_account_backup(self, output: BinaryIO, *, insights: bool, attachments: bool) -> None:
        """Stream the portable account backup into a file opened by the caller."""
        self._request(
            "GET",
            "/api/v2/backup/",
            params={"include_insights": str(insights).lower(), "include_attachments": str(attachments).lower()},
            headers={"Accept": "application/zip, application/json"},
            download=output,
        )

    @staticmethod
    def _format_error_details(details: Dict[str, Any]) -> str:
        """``{"end": ["In the future."]}`` -> ``(end: In the future.)``."""
        parts = []
        for field, problems in details.items():
            if isinstance(problems, (list, tuple)):
                text = " ".join(str(problem) for problem in problems)
            else:
                text = str(problems)
            parts.append(text if field == "non_field_errors" else f"{field}: {text}")
        return f"({'; '.join(parts)})"

    def get_token_with_password(self, username_or_email: str, password: str) -> str:
        """Fetch an auth token using username/email + password.

        Uses DRF's built-in token endpoint at /get-auth-token/.
        """
        url = f"{self.base_url}/get-auth-token/"
        resp = self._http(
            "POST",
            url,
            json={"username": username_or_email, "password": password},
            headers={"Accept": "application/json"},
            timeout=30,
            verify=self._verify,
        )
        if resp.status_code >= 400:
            try:
                data = resp.json()
                detail = self._error_detail(data, str(data))
            except (json.JSONDecodeError, ValueError):
                detail = resp.text.strip() or f"HTTP {resp.status_code}"
            raise APIError(f"Login failed: {detail}")

        try:
            data = resp.json()
        except (json.JSONDecodeError, ValueError):
            raise APIError(
                "Login failed: server returned an invalid JSON response."
            ) from None
        if not isinstance(data, dict):
            raise APIError("Login failed: server returned an invalid response.")
        token = data.get("token")
        if not token:
            raise APIError("Login failed: server did not return a token")
        return token

    def get_me(self) -> Dict[str, Any]:
        """Get the authenticated user's v2 identity response."""
        return self._request("GET", "/api/v2/me/")

    def get_cached_me(
        self, *, ttl_seconds: int = 3600, refresh: bool = False
    ) -> Dict[str, Any]:
        """Get the v2 user resource, using the local identity cache."""
        from .utils.user_cache import load_cached_user, save_cached_user

        if not refresh:
            snap = load_cached_user(ttl_seconds=ttl_seconds)
            if snap is not None:
                return snap.user

        user = self.get_me().get("user") or {}
        try:
            save_cached_user(user)
        except (OSError, IOError):
            pass
        return user

    # Timer endpoints

    def _v2_read_filter_params(
        self,
        *,
        project: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        context: Optional[str] = None,
        tags: Optional[List[str]] = None,
        exclude: Optional[List[str]] = None,
        note_snippet: Optional[str] = None,
        search: Optional[str] = None,
        related: bool = False,
        subprojects: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Build ID and date filters for session queries."""
        params: Dict[str, Any] = {}
        if project:
            project_id = self._resolve_project_id(project)
            params["project_ids"] = str(project_id)
            if subprojects:
                params["subproject_ids"] = ",".join(
                    str(subproject_id)
                    for subproject_id in self._resolve_subproject_ids(
                        project, project_id, list(subprojects)
                    )
                    or []
                )
        if start_date:
            params["start_date"] = start_date
        if end_date:
            params["end_date"] = end_date

        context_id, tag_ids = self._metadata_ids(context=context, tags=tags)
        if context_id is not None:
            params["context_ids"] = str(context_id)
        if tag_ids:
            params["tag_ids"] = ",".join(str(tag_id) for tag_id in tag_ids)
        if exclude:
            params["exclude_project_ids"] = ",".join(
                str(self._resolve_project_id(name)) for name in exclude
            )
        if note_snippet:
            params["note_snippet"] = note_snippet
        if search:
            params["search"] = search
            if related:
                params["related"] = "true"
        return params

    def related_search_status(self) -> Optional[str]:
        """Return ``included``/``unavailable`` after a related search, else None."""
        for key, value in self.last_response_headers.items():
            if key.lower() == "x-autumn-related":
                return str(value).strip().lower() or None
        return None

    def _all_v2_session_resources(
        self,
        params: Optional[Dict[str, Any]] = None,
        *,
        page_size: int = 100,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        """Fetch every v2 completed-session page from the requested offset."""
        resources: List[Dict[str, Any]] = []
        current_offset = offset
        base_params = dict(params or {})

        while True:
            page_params = {
                **base_params,
                "include": "note",
                "limit": page_size,
                "offset": current_offset,
            }
            page = self._request("GET", "/api/v2/sessions/", params=page_params)
            page_resources = list(page.get("sessions") or [])
            resources.extend(
                resource for resource in page_resources if isinstance(resource, dict)
            )
            total = int(page.get("total", current_offset + len(page_resources)))
            if not page_resources or current_offset + len(page_resources) >= total:
                break
            current_offset += len(page_resources)

        return resources

    @staticmethod
    def _to_utc_datetime(value: str) -> datetime:
        """Parse a supported CLI datetime value and return its UTC instant."""
        from .utils.datetime_parse import parse_user_datetime

        try:
            parsed = parse_user_datetime(value).dt
        except ValueError as original_error:
            parsed = None
            for date_format in ("%m-%d-%Y %H:%M:%S", "%m-%d-%Y"):
                try:
                    parsed = datetime.strptime(value, date_format)
                    break
                except ValueError:
                    continue
            if parsed is None:
                raise original_error
        return parsed.astimezone(timezone.utc)

    @classmethod
    def _to_utc_iso(cls, value: str) -> str:
        return cls._to_utc_datetime(value).isoformat()

    def _v2_projects(
        self, params: Optional[Dict[str, Any]] = None, *, page_size: int = 100
    ) -> List[Dict[str, Any]]:
        """Fetch every page from the ordered v2 project collection."""
        projects: List[Dict[str, Any]] = []
        offset = 0
        base_params = dict(params or {})

        while True:
            page_params = {**base_params, "limit": page_size, "offset": offset}
            page = self._request("GET", "/api/v2/projects/", params=page_params)
            resources = list(page.get("projects") or [])
            projects.extend(
                resource for resource in resources if isinstance(resource, dict)
            )
            total = int(page.get("total", len(projects)))
            if not resources or len(projects) >= total:
                break
            offset += len(resources)

        return projects

    def _resolve_project_id(self, name: str, *, ttl_seconds: int = 300) -> int:
        """Resolve a project name through v2 search, caching exact matches briefly."""
        cache_key = name.casefold()
        now = time.monotonic()
        cached = self._project_id_cache.get(cache_key)
        if cached is not None and now - cached[0] <= ttl_seconds:
            return cached[1]

        candidates = self._v2_projects({"search": name})
        # An icontains search can return many similarly named projects. In that
        # case, scan the complete ordered collection before choosing an exact name.
        if len(candidates) > 1:
            candidates = self._v2_projects()

        folded_matches = [
            project
            for project in candidates
            if str(project.get("name") or "").casefold() == cache_key
        ]
        if len(folded_matches) > 1:
            case_matches = [
                project for project in folded_matches if project.get("name") == name
            ]
            if len(case_matches) == 1:
                folded_matches = case_matches
            else:
                raise APIError(f"Project name is ambiguous: {name}")

        if folded_matches:
            project_id = int(folded_matches[0]["id"])
            self._project_id_cache[cache_key] = (now, project_id)
            return project_id
        raise APIError(f"Project not found: {name}")

    def _get_subprojects_for_resolution(
        self, project: str, project_id: int, *, ttl_seconds: int = 300
    ) -> List[Dict[str, Any]]:
        now = time.monotonic()
        cached = self._subproject_id_cache.get(project_id)
        if cached is not None and now - cached[0] <= ttl_seconds:
            return cached[1]

        result = self._request("GET", f"/api/v2/projects/{project_id}")
        subprojects = result.get("subprojects", [])
        normalized = [sub for sub in subprojects if isinstance(sub, dict)]
        self._subproject_id_cache[project_id] = (now, normalized)
        return normalized

    def _resolve_subproject_ids(
        self, project: str, project_id: int, names: Optional[List[str]]
    ) -> Optional[List[int]]:
        if names is None:
            return None
        if not names:
            return []

        known = self._get_subprojects_for_resolution(project, project_id)
        ids_by_name = {}
        for sub in known:
            sub_name = sub.get("name") or sub.get("subproject")
            sub_id = sub.get("id") or sub.get("subproject_id")
            if sub_name and sub_id is not None:
                ids_by_name[str(sub_name)] = sub_id
        folded = {key.casefold(): value for key, value in ids_by_name.items()}
        missing = [name for name in names if name.casefold() not in folded]
        if missing:
            raise APIError(f"Unknown subprojects: {', '.join(missing)}")
        return [int(folded[name.casefold()]) for name in names]

    def resolve_subproject_allocations(
        self, project: str, allocations: List[Tuple[str, int]]
    ) -> List[Tuple[int, int]]:
        """Resolve user-facing subproject names in an allocation list to IDs."""
        project_id = self._resolve_project_id(project)
        names = [name for name, _allocation_bp in allocations]
        subproject_ids = self._resolve_subproject_ids(project, project_id, names) or []
        return [
            (subproject_id, allocation_bp)
            for subproject_id, (_name, allocation_bp) in zip(
                subproject_ids, allocations
            )
        ]

    @staticmethod
    def _allocation_payload(
        allocations: List[Tuple[int, int]],
    ) -> List[Dict[str, int]]:
        return [
            {"subproject_id": int(subproject_id), "allocation_bp": int(allocation_bp)}
            for subproject_id, allocation_bp in allocations
        ]

    def _active_timer_resources(self) -> List[Dict[str, Any]]:
        result = self._request("GET", "/api/v2/timers/")
        return list(result.get("timers") or [])

    @staticmethod
    def newest_timer(resources: List[Dict[str, Any]]) -> Dict[str, Any]:
        if not resources:
            raise APIError("No active timer found.")

        def sort_key(resource: Dict[str, Any]) -> Tuple[datetime, int]:
            start = str(resource.get("start") or "")
            try:
                parsed = datetime.fromisoformat(start.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
            except ValueError:
                parsed = datetime.min.replace(tzinfo=timezone.utc)
            return parsed, int(resource.get("id") or 0)

        return max(
            resources,
            key=sort_key,
        )

    def _resolve_active_timer_target(
        self, session_id: Optional[int], project: Optional[str]
    ) -> Dict[str, Any]:
        if session_id is not None:
            return self._request("GET", f"/api/v2/sessions/{session_id}")

        resources = self._active_timer_resources()
        if project is not None:
            matches = [
                resource
                for resource in resources
                if ((resource.get("project") or {}).get("name") or "").casefold()
                == project.casefold()
            ]
        else:
            matches = resources
        return self.newest_timer(matches)

    def start_timer(
        self,
        project: str,
        subprojects: Optional[List[str]] = None,
        note: Optional[str] = None,
        stop_after: Optional[Any] = None,
    ) -> Dict:
        """Start a new timer."""
        start = datetime.now(timezone.utc).isoformat()
        project_id = self._resolve_project_id(project)
        subproject_ids = self._resolve_subproject_ids(project, project_id, subprojects)
        data = {"project_id": project_id, "start": start, "uuid": str(uuid4())}
        if subproject_ids:
            data["subproject_ids"] = subproject_ids
        if note:
            data["note"] = note
        if stop_after is not None:
            data["stop_after_minutes"] = stop_after
        return self._request(
            "POST", "/api/v2/timers/", json=data, retry_safe=True
        )

    def stop_timer(
        self,
        session_id: Optional[int] = None,
        project: Optional[str] = None,
        note: Optional[str] = None,
        allocations: Optional[List[Tuple[int, int]]] = None,
        reading: Optional[float] = None,
    ) -> Dict:
        """Stop the current timer, optionally logging a reading of its project's number."""
        target = self._resolve_active_timer_target(session_id, project)
        end = datetime.now(timezone.utc).isoformat()
        data = {"end": end}
        if note is not None:
            data["note"] = note
        if allocations is not None:
            data["subproject_allocations"] = self._allocation_payload(allocations)
        if reading is not None:
            data["reading"] = reading
        return self._request(
            "POST",
            f"/api/v2/timers/{target['id']}/stop/",
            json=data,
            retry_safe=True,
            headers={"If-Match": str(target["version"])},
        )

    def get_timer_status(
        self, session_id: Optional[int] = None, project: Optional[str] = None
    ) -> List[Dict]:
        """Get status of active timer(s)."""
        resources = self._active_timer_resources()
        if session_id is not None:
            resources = [
                resource for resource in resources if resource.get("id") == session_id
            ]
        if project is not None:
            resources = [
                resource
                for resource in resources
                if ((resource.get("project") or {}).get("name") or "").casefold()
                == project.casefold()
            ]
        return resources

    def update_timer_note(
        self, session_id: int, note: str, version: int
    ) -> Dict:
        """Replace the note of an active timer using optimistic concurrency."""
        return self._request(
            "PATCH",
            f"/api/v2/timers/{session_id}",
            json={"note": note},
            headers={"If-Match": str(version)},
        )

    def restart_timer(
        self, session_id: Optional[int] = None, project: Optional[str] = None
    ) -> Dict:
        """Restart a timer."""
        target = self._resolve_active_timer_target(session_id, project)
        data = {"start": datetime.now(timezone.utc).isoformat()}
        return self._request(
            "POST",
            f"/api/v2/timers/{target['id']}/restart/",
            json=data,
            headers={"If-Match": str(target["version"])},
        )

    def delete_timer(self, session_id: Optional[int] = None) -> int:
        """Delete a timer."""
        resources = self._active_timer_resources()
        matches = [
            resource for resource in resources if resource.get("id") == session_id
        ]
        if session_id is None:
            target = self.newest_timer(resources)
            target_id = target["id"]
        else:
            target = matches[0] if matches else None
            target_id = session_id
        headers = (
            {"If-Match": str(target["version"])} if target is not None else None
        )
        request_kwargs: Dict[str, Any] = {"retry_safe": True}
        if headers is not None:
            request_kwargs["headers"] = headers
        self._request("DELETE", f"/api/v2/timers/{target_id}", **request_kwargs)
        return target_id

    # Session endpoints

    def get_session(self, session_id: int) -> Dict:
        """Get one session by ID."""
        return self._request("GET", f"/api/v2/sessions/{session_id}")

    def log_activity(
        self,
        period: Optional[str] = None,
        project: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        context: Optional[str] = None,
        tags: Optional[List[str]] = None,
        exclude: Optional[List[str]] = None,
        search: Optional[str] = None,
        related: bool = False,
        subprojects: Optional[List[str]] = None,
    ) -> List[Dict]:
        """Get activity logs.

        With ``search`` the server orders rows by relevance (direct matches
        newest first, then related matches best first) and labels each row's
        ``match``.
        """
        if period and not start_date and not end_date:
            from .utils.periods import period_to_dates

            start_date, end_date = period_to_dates(period)
        params = self._v2_read_filter_params(
            project=project,
            start_date=start_date,
            end_date=end_date,
            context=context,
            tags=tags,
            exclude=exclude,
            search=search,
            related=related,
            subprojects=subprojects,
        )
        return self._all_v2_session_resources(params)

    def search_sessions(
        self,
        project: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        note_snippet: Optional[str] = None,
        active: Optional[bool] = None,
        limit: Optional[int] = None,
        offset: Optional[int] = None,
        context: Optional[str] = None,
        tags: Optional[List[str]] = None,
        exclude: Optional[List[str]] = None,
        search: Optional[str] = None,
        related: bool = False,
        ordering: Optional[str] = None,
        subprojects: Optional[List[str]] = None,
    ) -> List[Dict]:
        """Search sessions.

        ``search`` matches project names, subproject names and notes on the
        server; ``related`` adds meaning-based matches. ``ordering`` is
        ``relevance`` (the server default) or ``newest``.
        """
        params = self._v2_read_filter_params(
            project=project,
            start_date=start_date,
            end_date=end_date,
            context=context,
            tags=tags,
            exclude=exclude,
            note_snippet=note_snippet,
            search=search,
            related=related,
            subprojects=subprojects,
        )
        if ordering:
            params["ordering"] = ordering

        if active:
            result = self._request("GET", "/api/v2/timers/")
            resources = [
                resource
                for resource in result.get("timers") or []
                if isinstance(resource, dict)
            ]
            project_ids = {
                int(value)
                for value in str(params.get("project_ids", "")).split(",")
                if value
            }
            excluded_ids = {
                int(value)
                for value in str(params.get("exclude_project_ids", "")).split(",")
                if value
            }
            if project_ids:
                resources = [
                    resource
                    for resource in resources
                    if int((resource.get("project") or {}).get("id") or 0)
                    in project_ids
                ]
            if excluded_ids:
                resources = [
                    resource
                    for resource in resources
                    if int((resource.get("project") or {}).get("id") or 0)
                    not in excluded_ids
                ]
            if note_snippet:
                folded_note = note_snippet.casefold()
                resources = [
                    resource
                    for resource in resources
                    if folded_note in str(resource.get("note") or "").casefold()
                ]
            if search:
                # The timers endpoint has no search; mirror the server's
                # direct-match fields (project, subprojects, note) locally.
                folded_search = search.casefold()
                resources = [
                    resource
                    for resource in resources
                    if any(
                        folded_search in str(text or "").casefold()
                        for text in (
                            (resource.get("project") or {}).get("name"),
                            resource.get("note"),
                            *(
                                allocation.get("name")
                                for allocation in resource.get("subproject_allocations") or []
                                if isinstance(allocation, dict)
                            ),
                        )
                    )
                ]
            if offset:
                resources = resources[offset:]
            if limit:
                resources = resources[:limit]
        elif not limit:
            resources = self._all_v2_session_resources(params, offset=offset or 0)
        else:
            page_params = {**params, "include": "note", "limit": limit}
            if offset:
                page_params["offset"] = offset
            page = self._request("GET", "/api/v2/sessions/", params=page_params)
            resources = [
                resource
                for resource in page.get("sessions") or []
                if isinstance(resource, dict)
            ]

        return resources

    def track_session(
        self,
        project: str,
        start: str,
        end: str,
        subprojects: Optional[List[str]] = None,
        note: Optional[str] = None,
        allocations: Optional[List[Tuple[int, int]]] = None,
        reading: Optional[float] = None,
    ) -> Dict:
        """Track a completed session, optionally with a reading of its project's number."""
        project_id = self._resolve_project_id(project)
        subproject_ids = None
        if allocations is None:
            subproject_ids = self._resolve_subproject_ids(
                project, project_id, subprojects
            )
        start_utc = self._to_utc_datetime(start)
        end_utc = self._to_utc_datetime(end)
        if end_utc < start_utc:
            start_utc -= timedelta(days=1)
        data = {
            "project_id": project_id,
            "start": start_utc.isoformat(),
            "end": end_utc.isoformat(),
            "uuid": str(uuid4()),
        }
        if allocations is not None:
            data["subproject_allocations"] = self._allocation_payload(allocations)
        elif subproject_ids:
            data["subproject_ids"] = subproject_ids
        if note:
            data["note"] = note
        if reading is not None:
            data["reading"] = reading
        return self._request(
            "POST", "/api/v2/sessions/", json=data, retry_safe=True
        )

    # Project endpoints

    def _metadata_ids(
        self,
        *,
        context: Optional[Any] = None,
        tags: Optional[List[Any]] = None,
    ) -> Tuple[Optional[int], Optional[List[int]]]:
        """Resolve context/tag names (or numeric strings) through cached metadata."""
        context_id: Optional[int] = None
        tag_ids: Optional[List[int]] = None
        needs_context_lookup = context is not None and not str(context).isdigit()
        needs_tag_lookup = tags is not None and any(
            not str(tag).isdigit() for tag in tags
        )
        meta = (
            self.get_discovery_meta(ttl_seconds=300, refresh=False)
            if needs_context_lookup or needs_tag_lookup
            else {"contexts": [], "tags": []}
        )

        if context is not None and str(context).casefold() != "all":
            if str(context).isdigit():
                context_id = int(context)
            else:
                match = next(
                    (
                        item
                        for item in meta.get("contexts", [])
                        if str(item.get("name") or "").casefold()
                        == str(context).casefold()
                    ),
                    None,
                )
                if not match or match.get("id") is None:
                    raise APIError(
                        f"Unknown context: {context}. Create it with "
                        f"`autumn context new \"{context}\"` or list them with "
                        "`autumn context list`."
                    )
                context_id = int(match["id"])

        if tags is not None:
            known_tags = {
                str(item.get("name") or "").casefold(): item.get("id")
                for item in meta.get("tags", [])
            }
            tag_ids = []
            missing = []
            for tag in tags:
                if str(tag).isdigit():
                    tag_ids.append(int(tag))
                    continue
                tag_id = known_tags.get(str(tag).casefold())
                if tag_id is None:
                    missing.append(str(tag))
                else:
                    tag_ids.append(int(tag_id))
            if missing:
                raise APIError(f"Unknown tags: {', '.join(missing)}")

        return context_id, tag_ids

    def create_project(
        self,
        name: str,
        description: Optional[str] = None,
        context: Optional[str] = None,
        tags: Optional[List[str]] = None,
        due_date: Any = _UNSET,
        estimate_minutes: Any = _UNSET,
        metric: Any = _UNSET,
    ) -> Dict:
        """Create a new project."""
        context_id, tag_ids = self._metadata_ids(context=context, tags=tags)
        data: Dict[str, Any] = {"name": name}
        if description:
            data["description"] = description
        if context_id is not None:
            data["context_id"] = context_id
        if tag_ids is not None:
            data["tag_ids"] = tag_ids
        for key, value in (("due_date", due_date), ("estimate_minutes", estimate_minutes), ("metric", metric)):
            if value is not _UNSET:
                data[key] = value
        return self._request("POST", "/api/v2/projects/", json=data)


    def update_project_metadata(
        self,
        project: str,
        *,
        description: Any = _UNSET,
        status: Any = _UNSET,
        context: Any = _UNSET,
        tags: Any = _UNSET,
        start_date: Any = _UNSET,
        due_date: Any = _UNSET,
        estimate_minutes: Any = _UNSET,
        metric: Any = _UNSET,
    ) -> Dict:
        """Update project fields."""
        project_id = self._resolve_project_id(project)
        data: Dict[str, Any] = {}
        if description is not _UNSET:
            data["description"] = description
        if status is not _UNSET:
            data["status"] = status
        if context is not _UNSET:
            if context is None or context == "":
                context_id = None
            else:
                context_id, _ = self._metadata_ids(context=context)
            data["context_id"] = context_id
        if tags is not _UNSET:
            _, tag_ids = self._metadata_ids(tags=tags)
            data["tag_ids"] = tag_ids
        if start_date is not _UNSET:
            data["start_date"] = start_date
        for key, value in (("due_date", due_date), ("estimate_minutes", estimate_minutes), ("metric", metric)):
            if value is not _UNSET:
                data[key] = value
        return self._request(
            "PATCH", f"/api/v2/projects/{project_id}", json=data
        )


    def list_readings(self, project: str) -> Dict:
        project_id = self._resolve_project_id(project)
        return self._request("GET", f"/api/v2/projects/{project_id}/readings/")

    def create_reading(self, project: str, value: float, note: Optional[str] = None, recorded_at: Optional[str] = None) -> Dict:
        project_id = self._resolve_project_id(project)
        data = {"value": value}
        if note is not None:
            data["note"] = note
        if recorded_at is not None:
            data["recorded_at"] = recorded_at
        return self._request("POST", f"/api/v2/projects/{project_id}/readings/", json=data)

    def delete_reading(self, project: str, reading_id: int) -> None:
        project_id = self._resolve_project_id(project)
        self._request("DELETE", f"/api/v2/projects/{project_id}/readings/{reading_id}/", retry_safe=True)

    def set_subproject_completed(self, project: str, subproject: str, completed_at: Optional[str]) -> Dict:
        project_id = self._resolve_project_id(project)
        subproject_id = self._resolve_subproject_ids(project, project_id, [subproject])[0]
        return self._request("PATCH", f"/api/v2/subprojects/{subproject_id}", json={"completed_at": completed_at})

    def list_subprojects(self, project: str) -> List[Dict]:
        return self.list_subprojects_by_project_id(self._resolve_project_id(project))

    def list_subprojects_by_project_id(self, project_id: int) -> List[Dict]:
        resource = self._request("GET", f"/api/v2/projects/{project_id}")
        return [sub for sub in resource.get("subprojects") or [] if isinstance(sub, dict)]

    # Chart/analytics endpoints

    def list_sessions(
        self,
        project_name: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        context: Optional[str] = None,
        tags: Optional[List[str]] = None,
        exclude: Optional[List[str]] = None,
        search: Optional[str] = None,
        related: bool = False,
    ) -> List[Dict]:
        """List sessions (for charts)."""
        params = self._v2_read_filter_params(
            project=project_name,
            start_date=start_date,
            end_date=end_date,
            context=context,
            tags=tags,
            exclude=exclude,
            search=search,
            related=related,
        )
        return self._all_v2_session_resources(params)

    def list_contexts(self) -> Dict:
        return self._request("GET", "/api/v2/contexts/")

    def list_tags(self) -> Dict:
        return self._request("GET", "/api/v2/tags/")

    # Context and tag management

    def create_context(self, name: str, description: Optional[str] = None) -> Dict:
        """Create a context."""
        data: Dict[str, Any] = {"name": name}
        if description is not None:
            data["description"] = description
        return self._request("POST", "/api/v2/contexts/", json=data)

    def update_context(
        self, context_id: int, *, name: Any = _UNSET, description: Any = _UNSET
    ) -> Dict:
        """Update a context by ID."""
        data: Dict[str, Any] = {}
        if name is not _UNSET:
            data["name"] = name
        if description is not _UNSET:
            data["description"] = description
        return self._request(
            "PATCH", f"/api/v2/contexts/{context_id}", json=data
        )

    def delete_context(self, context_id: int) -> None:
        """Delete a context by ID."""
        self._request(
            "DELETE", f"/api/v2/contexts/{context_id}", retry_safe=True
        )

    def create_tag(self, name: str, color: Optional[str] = None) -> Dict:
        """Create a tag."""
        data: Dict[str, Any] = {"name": name}
        if color is not None:
            data["color"] = color
        return self._request("POST", "/api/v2/tags/", json=data)

    def update_tag(self, tag_id: int, *, name: Any = _UNSET, color: Any = _UNSET) -> Dict:
        """Update a tag by ID."""
        data: Dict[str, Any] = {}
        if name is not _UNSET:
            data["name"] = name
        if color is not _UNSET:
            data["color"] = color
        return self._request("PATCH", f"/api/v2/tags/{tag_id}", json=data)

    def delete_tag(self, tag_id: int) -> None:
        """Delete a tag by ID."""
        self._request("DELETE", f"/api/v2/tags/{tag_id}", retry_safe=True)

    # Commitment endpoints

    @staticmethod
    def _numeric_id(value: Any) -> Optional[int]:
        text = str(value)
        return int(text) if text.isdigit() else None

    def _resolve_commitment_context_id(self, value: Any) -> int:
        numeric = self._numeric_id(value)
        if numeric is not None:
            return numeric
        context_id, _ = self._metadata_ids(context=value)
        if context_id is None:
            raise APIError(f"Unknown context: {value}")
        return context_id

    def _resolve_commitment_tag_ids(self, values: List[Any]) -> List[int]:
        _, tag_ids = self._metadata_ids(tags=values)
        return tag_ids or []

    def _resolve_commitment_subproject_id(self, value: Any) -> int:
        numeric = self._numeric_id(value)
        if numeric is not None:
            return numeric
        project, separator, subproject = str(value).partition("/")
        if not separator or not project.strip() or not subproject.strip():
            raise APIError(
                f"Subproject must be written as Project/Subproject: {value}"
            )
        project = project.strip()
        project_id = self._resolve_project_id(project)
        ids = self._resolve_subproject_ids(project, project_id, [subproject.strip()])
        return int((ids or [])[0])

    def resolve_commitment_target_id(
        self, aggregation_type: str, target: str, project: Optional[str] = None
    ) -> int:
        """Resolve a commitment target name or numeric ID."""
        numeric = self._numeric_id(target)
        if aggregation_type == "project":
            return numeric or self._resolve_project_id(target)
        if aggregation_type == "subproject":
            if numeric is not None:
                return numeric
            qualified = f"{project}/{target}" if project else target
            return self._resolve_commitment_subproject_id(qualified)
        if aggregation_type == "context":
            return self._resolve_commitment_context_id(target)
        if aggregation_type == "tag":
            return self._resolve_commitment_tag_ids([target])[0]
        raise APIError(f"Unknown aggregation type: {aggregation_type}")

    def list_commitments(
        self,
        *,
        active: Optional[bool] = None,
        aggregation_type: Optional[str] = None,
        streak: bool = False,
    ) -> List[Dict]:
        """List commitments, optionally filtering by active state or aggregation."""
        params = {"include": "streak"} if streak else None
        result = self._request("GET", "/api/v2/commitments/", params=params)
        return [
            resource
            for resource in result.get("commitments") or []
            if isinstance(resource, dict)
            and (active is None or resource.get("active") is active)
            and (
                aggregation_type is None
                or resource.get("aggregation_type") == aggregation_type
            )
        ]

    def get_commitment(self, commitment_id: int) -> Dict:
        """Get one commitment in its full representation."""
        return self._request("GET", f"/api/v2/commitments/{commitment_id}")

    def create_commitment(self, data: Dict[str, Any]) -> Dict:
        return self._request("POST", "/api/v2/commitments/", json=data)

    def update_commitment(
        self, commitment_id: int, data: Dict[str, Any], *, version: int
    ) -> Dict:
        return self._request(
            "PATCH",
            f"/api/v2/commitments/{commitment_id}",
            json=data,
            headers={"If-Match": str(version)},
        )

    def delete_commitment(self, commitment_id: int) -> None:
        self._request(
            "DELETE", f"/api/v2/commitments/{commitment_id}", retry_safe=True
        )

    def restart_commitment(
        self,
        commitment_id: int,
        *,
        keep_balance: bool,
        changes: Optional[Dict[str, Any]] = None,
    ) -> Dict:
        """Restart a commitment into a new generation without automatic retry."""
        payload: Dict[str, Any] = {"keep_balance": keep_balance}
        if changes:
            payload["changes"] = changes
        return self._request(
            "POST",
            f"/api/v2/commitments/{commitment_id}/restart/",
            json=payload,
        )

    def adjust_commitment(
        self, commitment_id: int, *, amount: int, reason: Optional[str] = None
    ) -> Dict:
        """Apply a manual commitment ledger adjustment without automatic retry."""
        payload: Dict[str, Any] = {"amount": amount}
        if reason is not None:
            payload["reason"] = reason
        return self._request(
            "POST",
            f"/api/v2/commitments/{commitment_id}/adjustments/",
            json=payload,
        )

    def get_discovery_meta(
        self, *, ttl_seconds: int = 300, refresh: bool = False
    ) -> Dict[str, Any]:
        """Get cached discovery metadata: contexts + tags.

        Returns the contexts and tags used for resolving filters.

        This reduces repeated calls for commands that need to resolve filters.
        """
        from .utils.meta_cache import load_cached_snapshot, save_cached_snapshot

        if not refresh:
            snap = load_cached_snapshot(ttl_seconds=ttl_seconds)
            if snap is not None:
                return {"contexts": snap.contexts, "tags": snap.tags}

        contexts = self.list_contexts().get("contexts", [])
        tags = self.list_tags().get("tags", [])

        try:
            save_cached_snapshot(contexts, tags)
        except (OSError, IOError):
            pass

        return {"contexts": contexts, "tags": tags}

    def get_discovery_projects(
        self, *, ttl_seconds: int = 300, refresh: bool = False
    ) -> List[Dict]:
        """Get cached projects list for discovery/resolution.

        Keep the status order used by project selection and name resolution.
        """
        from .utils.projects_cache import load_cached_projects, save_cached_projects

        if not refresh:
            snap = load_cached_projects(ttl_seconds=ttl_seconds)
            if snap is not None:
                return snap.projects

        resources = self.list_projects()
        projects = [
            project
            for status in ("active", "paused", "complete", "archived")
            for project in resources
            if project.get("status") == status
        ]

        try:
            save_cached_projects(projects)
        except (OSError, IOError):
            pass

        return projects

    # Subproject management

    def create_subproject(
        self,
        parent_project: str,
        name: str,
        description: Optional[str] = None,
    ) -> Dict:
        """Create a new subproject under an existing project."""
        project_id = self._resolve_project_id(parent_project)
        data = {"name": name}
        if description:
            data["description"] = description
        return self._request(
            "POST", f"/api/v2/projects/{project_id}/subprojects/", json=data
        )


    # Project status management

    def mark_project_status(self, project: str, status: str) -> Dict:
        """Mark a project with a new status (active, paused, complete, archived)."""
        project_id = self._resolve_project_id(project)
        return self._request(
            "PATCH", f"/api/v2/projects/{project_id}", json={"status": status}
        )


    # Rename operations

    def rename_project(self, old_name: str, new_name: str) -> Dict:
        """Rename a project."""
        project_id = self._resolve_project_id(old_name)
        return self._request(
            "PATCH", f"/api/v2/projects/{project_id}", json={"name": new_name}
        )


    def rename_subproject(
        self, project: str, old_subproject: str, new_subproject: str
    ) -> Dict:
        """Rename a subproject within a project."""
        project_id = self._resolve_project_id(project)
        subproject_id = self._resolve_subproject_ids(
            project, project_id, [old_subproject]
        )[0]
        return self._request(
            "PATCH",
            f"/api/v2/subprojects/{subproject_id}",
            json={"name": new_subproject},
        )


    # Delete operations

    def delete_project(self, project: str) -> None:
        """Delete a project and all its sessions."""
        project_id = self._resolve_project_id(project)
        self._request("DELETE", f"/api/v2/projects/{project_id}", retry_safe=True)

    def delete_subproject(self, project: str, subproject: str) -> None:
        """Delete a subproject from a project."""
        project_id = self._resolve_project_id(project)
        subproject_id = self._resolve_subproject_ids(
            project, project_id, [subproject]
        )[0]
        self._request(
            "DELETE", f"/api/v2/subprojects/{subproject_id}", retry_safe=True
        )

    # Export

    def export_data(
        self,
        project: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        context: Optional[Any] = None,
        tags: Optional[List[Any]] = None,
        compress: bool = False,
        autumn_compatible: bool = True,
        legacy: bool = False,
        search: Optional[str] = None,
        related: bool = False,
    ) -> Dict:
        """Export data as JSON (format 2 by default; legacy=True for format 1).

        ``context`` and ``tags`` accept names or IDs.
        """
        params: Dict[str, Any] = {}
        if legacy:
            # Heritage format-1 document via the v2 endpoint.
            params["export_format"] = "1"
            if autumn_compatible:
                params["autumn_compatible"] = "true"
        if project:
            params["project_ids"] = str(self._resolve_project_id(project))
        if start_date:
            params["start_date"] = start_date
        if end_date:
            params["end_date"] = end_date
        context_id, tag_ids = self._metadata_ids(
            context=context, tags=list(tags) if tags else None
        )
        if context_id is not None:
            params["context_ids"] = str(context_id)
        if tag_ids:
            params["tag_ids"] = ",".join(str(tag_id) for tag_id in tag_ids)
        if search:
            params["search"] = search
            if related:
                params["related"] = "true"
        if compress:
            params["compress"] = "true"
        return self._request("GET", "/api/v2/export/", params=params)

    # Import

    def import_data(
        self,
        *,
        data: Optional[Dict[str, Any]] = None,
        data_compressed: Optional[str] = None,
        force: bool = False,
        merge: bool = False,
        tolerance: int = 2,
        autumn_import: bool = False,
        context: Optional[str] = None,
    ) -> Dict:
        """Import an export payload into the user's projects.

        Exactly one of ``data`` and ``data_compressed`` must be supplied.  The
        latter is the opaque string returned by a compressed export.
        Format-2 imports are atomic and use session UUIDs. Format-1 imports
        keep their merge and tolerance options on the same endpoint.
        """
        if (data is None) == (data_compressed is None):
            raise ValueError("Provide exactly one of data or data_compressed")

        if isinstance(data, dict) and data.get("format") == 2:
            return self._request(
                "POST", "/api/v2/import/", json={"data": data, "force": force}
            )

        # Heritage format-1 payloads go to the v2 endpoint too (it accepts the
        # legacy merge/tolerance/autumn_import/context options for format 1).
        payload: Dict[str, Any] = {
            "force": force,
            "merge": merge,
            "tolerance": tolerance,
            "autumn_import": autumn_import,
        }
        if data is not None:
            payload["data"] = data
        else:
            payload["data_compressed"] = data_compressed
        if context is not None:
            payload["context"] = context
        return self._request("POST", "/api/v2/import/", json=payload)

    # Project details and search

    def get_project(self, name: str) -> Dict:
        """Get detailed information about a single project."""
        project_id = self._resolve_project_id(name)
        return self.get_project_by_id(project_id)

    def get_project_by_id(self, project_id: int) -> Dict:
        """Get a project by stable ID, including its current name."""
        resource = self._request("GET", f"/api/v2/projects/{project_id}")
        if name := resource.get("name"):
            self._project_id_cache[name.casefold()] = (time.monotonic(), project_id)
        return resource

    def search_projects(
        self, search_term: str, status: Optional[str] = None, related: bool = False
    ) -> List[Dict]:
        """Search projects by name, subprojects, description and notes."""
        return self.list_projects(search=search_term, status=status, related=related)

    def get_project_totals(
        self,
        project: str,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        context: Optional[str] = None,
        tags: Optional[List[str]] = None,
        search: Optional[str] = None,
        related: bool = False,
    ) -> Tuple[Dict, List[Dict]]:
        """Fetch v2 totals and subproject tally entries for the same filters."""
        params = self._v2_read_filter_params(
            project=project, start_date=start_date, end_date=end_date,
            context=context, tags=tags, search=search, related=related,
        )
        totals = self._request("GET", "/api/v2/reports/totals/", params=params)
        return totals, self._get_tallies(dict(params, by="subproject"))

    def search_subprojects(self, project: str, search_term: str) -> List[Dict]:
        subprojects = self.list_subprojects(project)
        term = search_term.casefold()
        matches = [sub for sub in subprojects if term in (sub.get("name") or "").casefold()]
        return matches or subprojects

    def merge_projects(
        self, project1: str, project2: str, new_project_name: str
    ) -> Dict:
        """Merge two projects into a new one."""
        source_ids = [
            self._resolve_project_id(project1),
            self._resolve_project_id(project2),
        ]
        return self._request(
            "POST",
            "/api/v2/projects/merge/",
            json={"source_ids": source_ids, "new_name": new_project_name},
        )


    def merge_subprojects(
        self, project_id: int, subproject1: str, subproject2: str, new_subproject_name: str
    ) -> Dict:
        """Merge two subprojects into a new one within a project."""
        source_ids = self._resolve_subproject_ids(
            "", project_id, [subproject1, subproject2]
        )
        return self._request(
            "POST",
            "/api/v2/subprojects/merge/",
            json={
                "project_id": project_id,
                "source_ids": source_ids,
                "new_name": new_subproject_name,
            },
        )


    def list_projects(
        self,
        status: Optional[str] = None,
        context: Optional[str] = None,
        tags: Optional[List[str]] = None,
        search: Optional[str] = None,
        exclude: Optional[List[str]] = None,
        related: bool = False,
    ) -> List[Dict]:
        """List projects with optional filters."""
        context_id, tag_ids = self._metadata_ids(context=context, tags=tags)
        params: Dict[str, Any] = {}
        if status:
            params["status"] = status
        if context_id is not None:
            params["context_ids"] = str(context_id)
        if tag_ids:
            params["tag_ids"] = ",".join(str(tag_id) for tag_id in tag_ids)
        if search:
            params["search"] = search
            if related:
                params["related"] = "true"
        if exclude:
            excluded_ids = [self._resolve_project_id(name) for name in exclude]
            params["exclude_project_ids"] = ",".join(
                str(project_id) for project_id in excluded_ids
            )
        return self._v2_projects(params)

    def edit_session(
        self,
        session_id: int,
        project: Optional[str] = None,
        subprojects: Optional[List[str]] = None,
        start: Optional[str] = None,
        end: Optional[str] = None,
        note: Optional[str] = None,
        allocations: Optional[List[Tuple[int, int]]] = None,
        append_note: Optional[str] = None,
    ) -> Dict:
        """Edit an existing completed session in place."""
        current = self._request("GET", f"/api/v2/sessions/{session_id}")
        current_project = current.get("project") or {}
        effective_project = project or current_project.get("name")
        if project is not None:
            project_id = self._resolve_project_id(project)
        else:
            project_id = current_project.get("id")

        data: Dict[str, Any] = {}
        if project is not None:
            data["project_id"] = project_id
        if allocations is not None:
            data["subproject_allocations"] = self._allocation_payload(allocations)
        elif subprojects is not None:
            data["subproject_ids"] = self._resolve_subproject_ids(
                effective_project, int(project_id), subprojects
            )
        if start is not None:
            data["start"] = self._to_utc_iso(start)
        if end is not None:
            data["end"] = self._to_utc_iso(end)
        if note is not None:
            data["note"] = note
        elif append_note is not None:
            current_note = str(current.get("note") or "")
            data["note"] = (
                f"{current_note}\n\n{append_note}" if current_note else append_note
            )

        return self._request(
            "PATCH",
            f"/api/v2/sessions/{session_id}",
            json=data,
            headers={"If-Match": str(current["version"])},
        )

    def delete_session(self, session_id: int) -> None:
        """Delete a completed/saved session by ID."""
        self._request(
            "DELETE", f"/api/v2/sessions/{session_id}", retry_safe=True
        )

    # Chart data endpoints

    def _get_tallies(self, params: Dict[str, Any]) -> List[Dict]:
        result = self._request("GET", "/api/v2/reports/tallies/", params=params)
        return [entry for entry in result.get("entries") or [] if isinstance(entry, dict)]

    def list_tallies(
        self,
        by: str,
        *,
        project: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        context: Optional[str] = None,
        tags: Optional[List[str]] = None,
        search: Optional[str] = None,
        related: bool = False,
    ) -> List[Dict]:
        """Get time tallies by project, subproject, context, status or tag."""
        params = self._v2_read_filter_params(
            project=project, start_date=start_date, end_date=end_date,
            context=context, tags=tags, search=search, related=related,
        )
        return self._get_tallies({"by": by, **params})

    def get_hierarchy(
        self,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        search: Optional[str] = None,
        related: bool = False,
    ) -> Dict:
        """Get nested Context → Project → Subproject hierarchy with time totals."""
        params = self._v2_read_filter_params(
            start_date=start_date,
            end_date=end_date,
            search=search,
            related=related,
        )
        return self._request("GET", "/api/v2/reports/hierarchy/", params=params)

    def get_heatmap_cells(
        self,
        project: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        context: Optional[str] = None,
        tags: Optional[List[str]] = None,
        search: Optional[str] = None,
        related: bool = False,
    ) -> List[Dict[str, Any]]:
        """Weekday/hour heatmap cells aggregated by the server.

        Each cell is ``{"weekday", "hour", "average_hours"}`` with Sunday as
        weekday 0 and hours in the account's timezone, the same numbers the
        web chart shows. Sessions are split across every clock hour they span.
        """
        params = self._v2_read_filter_params(
            project=project,
            start_date=start_date,
            end_date=end_date,
            context=context,
            tags=tags,
            search=search,
            related=related,
        )
        # The charts view also honours a legacy session-stored context; "all"
        # keeps it from narrowing results beyond the explicit filters.
        params.update(chart_type="heatmap", aggregate="true", context="all")
        result = self._request("GET", "/api/v2/reports/charts/", params=params)
        rows = result if isinstance(result, list) else []
        return [row for row in rows if isinstance(row, dict)]
