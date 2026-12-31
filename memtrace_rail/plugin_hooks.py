"""The ``pre_tool_call`` plugin hook (install path A).

Registered via ``ctx.register_hook("pre_tool_call", ...)``. Hermes invokes the
callback with keyword arguments (``tool_name``, ``args``, ``task_id``,
``session_id``, ...); returning ``{"action": "block", "message": ...}`` stops the
call and delivers the message as the tool result, ``None`` proceeds. Every
failure path returns ``None`` (fail open) so a Rail outage never blocks tool
execution -- the host fails closed only past its ``hook_callback_timeout`` cap,
which ``config.client_timeout_s()`` keeps the bounded subprocess call clear of.
"""

from __future__ import annotations

import inspect
import logging
import os
from collections.abc import Callable
from typing import Any

from . import backend, pregate, route_client, translate

logger = logging.getLogger("memtrace_rail")

#: Bound on exception text reaching debug logs (privacy: no unbounded payloads).
_LOG_TEXT_LIMIT = 160


def _brief(exc: BaseException) -> str:
    text = str(exc) or type(exc).__name__
    return text[:_LOG_TEXT_LIMIT]


def _session_cwd(task_id: str) -> str:
    """Recorded cwd of the terminal session (native persistent-shell state), "" if none."""
    if not task_id:
        return ""
    try:
        from tools.terminal_tool import tool_session_cwd

        cwd = tool_session_cwd(task_id)
        if cwd:
            return str(cwd)
    except Exception as exc:  # noqa: BLE001 -- guarded core import, fail open
        logger.debug("memtrace rail: session cwd lookup unavailable (%s)", _brief(exc))
    return ""


def _config_cwd() -> str:
    """The terminal config cwd (``TERMINAL_CWD``/backend default) that Hermes
    file tools resolve a relative search path against; ``""`` when unresolvable.

    A valid path keeps its identity: trimming is an EMPTINESS test only. On a
    multi-directory host ``workspace`` and ``workspace `` (trailing space) are
    sibling directories, and trimming would anchor the deny to the wrong one
    (Vera t_2a9ea7e1 comment 472 case 1).
    """
    try:
        from tools.terminal_tool import _get_env_config

        cwd = _get_env_config().get("cwd")
        if not isinstance(cwd, str) or not cwd.strip():
            return ""
        return cwd
    except Exception as exc:  # noqa: BLE001 -- guarded core import, fail open
        logger.debug("memtrace rail: config cwd lookup unavailable (%s)", _brief(exc))
        return ""


def _override_cwd(task_id: str) -> tuple[str, bool, bool]:
    """A registered task cwd override as ``(cwd, PRESENT, PROVEN)``.

    The core's cold chain honors ``overrides.get("cwd") or recorded_cwd or
    config["cwd"]`` -- any TRUTHY value wins, strings and PathLikes alike.
    Rail proves only strings, so a truthy non-str override is PRESENT but
    UNPROVEN: the caller abstains rather than reading it as absent and
    falling through to a lower-priority base the search never reached
    (Vera t_5fa3133e finding 2: a whitespace-only override collapsed into "no
    override" denied for the config workspace; Vera t_452aa798 finding 2: a
    plain absolute ``Path`` registered through the real override API made the
    native search resolve in B while the candidate and its exact parent
    spawned the deny in A). ``("", False, False)``: absent -- falsy per the
    core's truthiness chain (``None``, ``""``, ``0``) -- or the lookup failed.
    """
    try:
        from tools.terminal_tool import resolve_task_overrides

        cwd = resolve_task_overrides(task_id).get("cwd")
        if not cwd:
            return "", False, False  # falsy: the core's truthy chain skips it
        if isinstance(cwd, str):
            return cwd, True, True
        return "", True, False  # truthy non-str (PathLike): present, unproven
    except Exception as exc:  # noqa: BLE001 -- guarded core import, fail open
        logger.debug("memtrace rail: cwd override lookup unavailable (%s)", _brief(exc))
        return "", False, False


def _container_task_key(raw: str) -> str:
    """The core's collapsed cache key for *raw* (``_resolve_container_task_id``),
    or *raw* itself when that seam is unreadable (a synthetic core caches nothing,
    so the raw key is the only possible one)."""
    try:
        from tools import terminal_tool

        return str(terminal_tool._resolve_container_task_id(raw))
    except Exception as exc:  # noqa: BLE001 -- guarded core import, fail open
        logger.debug("memtrace rail: container key lookup unavailable (%s)", _brief(exc))
        return raw


def _lookup_shape_supported(lookup: object) -> bool:
    """True only when *lookup* is callable with a READABLE signature that
    accepts the supported three positional arguments ``(key, fallback,
    backends)`` -- the modern ``_lookup_active_env`` call shape (d8778557
    ``_get_file_ops`` calls ``_lookup_active_env(task_id, None, backends)``).

    Mere callability is not proof (Vera t_274436f3 finding 2): a host whose
    lookup takes fewer positional arguments makes the native operation reject
    the three-argument call with ``TypeError`` and report its own error, so a
    mirror decision taken there is unfaithful. An incompatible arity or an
    unreadable signature is unproven: the caller abstains with zero contacts
    and zero writes. The signature is inspected, never called -- the mutating
    native lookup itself is not invoked to discover the shape.
    """
    if not callable(lookup):
        return False
    try:
        parameters = list(inspect.signature(lookup).parameters.values())
    except (ValueError, TypeError):
        return False
    positional = sum(
        1 for p in parameters
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY,
                      inspect.Parameter.POSITIONAL_OR_KEYWORD)
    )
    return positional >= 3 or any(p.kind is inspect.Parameter.VAR_POSITIONAL
                                  for p in parameters)


def _eligibility_surface(planned: object, cached: object, lookup: object) -> bool:
    """True when the host presents the modern eligibility API in ANY form.

    Positive legacy identification (Vera t_9790620d finding 2): the legacy
    contract is the total absence of every eligibility marker --
    ``_planned_backends``, ``_cached_env_on_backend`` and a three-argument
    ``_lookup_active_env`` (the modern form; the older core's two-argument
    lookup is not an eligibility API). A marker present in some form but
    unusable makes the host a recognized/partial modern or unknown shape whose
    proof inputs are unavailable: the caller must abstain, never take the
    legacy read, because the native operation on such a host reports its own
    planner/unavailability error rather than searching.
    """
    if planned is not None or cached is not None:
        return True
    if not callable(lookup):
        return False
    try:
        inspect.signature(lookup)
    except (ValueError, TypeError):
        return True  # an unreadable signature is an unidentifiable shape: abstain
    return _lookup_shape_supported(lookup)


def _live_env(raw: str, key: str) -> tuple[str, str | None, bool]:
    """The terminal env the native file tool REUSES for this task.

    ``(cwd, tag, True)`` with a non-empty cwd: the native search runs in that
    env's workspace, so anchor the deny there. ``("", None, True)``: a proven
    miss -- the core cold-creates from the cold chain. ``("", None, False)``:
    UNPROVEN -- the lookup failed, or the cached object is PRESENT but cannot
    prove the effective workspace; the caller abstains instead of guessing.

    A present object is unproven when it carries no ``str`` backend tag (the
    core reuses it ungated, so its locality is unknown here) or when its cwd is
    empty/unusable (the object names no workspace; the native search may still
    resolve through the retained wrapper, which this proof cannot see). Treating
    that shape as a proven miss let the cold chain substitute a DIFFERENT base
    and deny after one contact where the reuse proved nothing
    (Vera t_5fa3133e finding 3; Vera t_37a220f9 finding 1: collapsing an
    unreadable eligibility seam into a miss made the candidate route the startup
    override A where the real older core searches in the live env B).

    ``tag`` is the reused env's own ``env_type`` when it carries a ``str`` tag,
    else ``None``: the locality proof for the object the search really uses.
    Configured locality is NOT effective locality on the older core, whose
    ``_get_file_ops`` reuses the cached env with no tag predicate at all, so a
    docker-tagged object is reused while the plan says local (Vera t_6f1a2bc8
    finding 4).

    Mirrors ``_get_file_ops`` per shape, with the NATIVE FILE TOOL's own lookup
    keys -- not the related terminal helper's:

    - new core (d8778557): the proof calls the lookup's OWN primitives --
      ``_cached_env_on_backend(key, backends)`` then ``admit_env(env)``,
      mirroring ``_lookup_active_env``'s key loop (``(key, None)`` locally,
      ``(key,)`` only when hosted) -- under the hook's own ``_env_lock``
      entry, MINUS the lookup's ``_last_activity`` activity write. The file
      tool passes ``None`` as the raw-task fallback, so an env cached under
      the originating raw task id while this call collapses to another key is
      NOT reused by the search; honoring it anchored the deny to a workspace
      the search never entered (Vera t_6f1a2bc8 finding 2). No
      snapshot/restore machinery exists: the hook performs zero lifecycle
      writes on hit, genuine miss and admission refusal alike, so a
      concurrent native refresh and the reaper's lock-free phase-0 refresh
      (lifecycle.py:184, a core property the proof neither causes nor can
      exclude) survive the proof untouched (Vera t_aac350d4 finding #593;
      Iris t_800c4b1a #597 architecture A; Quinn t_a3bab515 #602; Vera
      t_f9c5d686 #612). Faithfulness: the mirror decides identically to the
      wrapper on every shape probed at both pinned cores; a modern shape
      whose proof primitives are individually missing or noncallable abstains
      unproven with zero contacts -- never a fall-through to the legacy read
      and never an AttributeError-driven silent decision change.
    - older core (c8187f24): the legacy contract is POSITIVELY identified by
      the total absence of every eligibility marker (``_planned_backends``,
      ``_cached_env_on_backend``, a three-argument ``_lookup_active_env``), so
      the old ``_get_file_ops``'s ungated ``_active_environments[key]`` reuse
      read is authoritative; no core upgrade is required. The legacy read
      writes nothing. A marker present in any form but unusable (missing,
      noncallable or raising) makes the host a recognized/partial modern or
      unknown shape: its unavailable proof input abstains with zero contacts
      and no writes, never the legacy read (Vera t_9790620d finding 2: on real
      d8778557 a changed-only planner made the native operation report the
      unavailable planner while the candidate returned a fixture block after
      one contact).
    - no live seam at all (synthetic/fake core): nothing is cached anywhere ->
      proven miss; the cold chain is the only state.
    """
    try:
        from tools import terminal_tool
    except Exception as exc:  # noqa: BLE001 -- guarded core import
        logger.debug("memtrace rail: live env seam unreadable (%s)", _brief(exc))
        return "", None, False
    try:
        planned = getattr(terminal_tool, "_planned_backends", None)
        cached = getattr(terminal_tool, "_cached_env_on_backend", None)
        lookup = getattr(terminal_tool, "_lookup_active_env", None)
        lock = getattr(terminal_tool, "_env_lock", None)
        env = None
        if _eligibility_surface(planned, cached, lookup):
            # Modern core (d8778557 shape), or a host presenting the
            # eligibility API in any form: the pure-read proof is the only
            # authoritative reuse read. Every proof input is individually
            # checked: an unavailable one (missing, noncallable or raising)
            # is an unproven abstain with zero contacts and no writes --
            # never a fall-through to the legacy read (which would route a
            # seeded env where the native operation reports its own planner
            # error; Vera t_9790620d finding 2) and never an
            # AttributeError-driven silent decision change (Quinn #602 Q1).
            if not callable(planned):
                logger.debug("memtrace rail: eligibility planner unavailable; abstaining")
                return "", None, False
            from terminal_backends.hosted_scope import admit_env, hosted_scope
            if not (callable(cached) and callable(lookup) and lock is not None
                    and callable(admit_env) and callable(hosted_scope)):
                logger.debug("memtrace rail: modern eligibility seam unreadable; abstaining")
                return "", None, False
            # Validate the lookup CALL SHAPE before treating the mirror as
            # authoritative (Vera t_274436f3 finding 2): the planner/cache
            # markers short-circuit the surface signature check, so mere
            # callability is not proof here. The native three-argument call
            # must be acceptable; an incompatible arity or unreadable shape
            # makes the native operation report its own TypeError, so the
            # mirror abstains with zero contacts and zero writes. The shape is
            # inspected, never invoked -- the mutating native lookup is not
            # called to discover it.
            if not _lookup_shape_supported(lookup):
                logger.debug("memtrace rail: modern lookup call shape unproven; abstaining")
                return "", None, False
            backends = planned(raw)
            with lock:
                # Mirror ``_lookup_active_env``'s key loop with the core's OWN
                # lock-free primitives -- MINUS its ``_last_activity`` write:
                # ``_cached_env_on_backend(k, backends)``, then ``admit_env``
                # on the first truthy-key hit. ``(key, None)`` locally and
                # ``(key,)`` only when hosted (the None iteration is a no-op
                # today, mirrored for fidelity). No snapshot/restore: the hook
                # writes nothing on hit, miss or refusal, so the lock-free
                # reaper's phase-0 refresh (lifecycle.py:184) survives the
                # proof and no adapter write races it (Vera #593; Iris #597
                # architecture A). An admission refusal is terminal: it
                # propagates to the unproven abstain below, having written
                # nothing.
                for k in (key, None) if hosted_scope() is None else (key,):
                    candidate = cached(k, backends)
                    if k and candidate is not None:
                        env = admit_env(candidate)
                        break
        else:
            # Legacy contract positively identified: no eligibility marker at
            # all (the c8187f24 shape), so the legacy ungated
            # ``_active_environments[key]`` read is authoritative and writes
            # nothing. Synthetic core: no seam at all -> proven miss below.
            # UNCHANGED from the candidate (Quinn #602 Q1/Q4, Vera #612 Q5).
            active = getattr(terminal_tool, "_active_environments", None)
            if active is not None and lock is not None:
                with lock:
                    env = active.get(key)
        if env is None:
            return "", None, True
        tag = getattr(env, "env_type", None)
        if not isinstance(tag, str):
            return "", None, False  # present but unproven: untagged reuse
        cwd = getattr(env, "cwd", None)
        if isinstance(cwd, str) and cwd.strip():
            return cwd, tag, True
        return "", None, False  # present but unproven: empty/unusable cwd
    except Exception as exc:  # noqa: BLE001 -- seam present, lookup failed
        logger.debug("memtrace rail: live env cwd lookup failed (%s)", _brief(exc))
        return "", None, False


def _rescue_fill_is_effective(raw: str) -> bool:
    """True only when the core's FILL-ONLY wrapper rescue writes the record the
    native cold creation actually reads.

    ``_get_file_ops`` rescues ``record_session_cwd(raw, wrapper.cwd)`` while
    ``_create_terminal_env_for_file_ops`` reads ``tool_session_cwd(raw)`` =
    ``get_session_cwd(session_cwd_key(raw))``. Both sides qualify their key, so
    the rescue is authoritative only when those keys coincide. When a
    conversation key is bound and differs from the raw task id, the fill lands
    under a key the read never reaches and the search cold-creates from the
    config default instead (Vera t_6f1a2bc8 finding 1: the candidate treated the
    wrapper as authoritative and emitted a synthetic deny for B where the real
    native call found A). An unreadable seam is unproven, never assumed equal.
    """
    try:
        from tools.terminal_tool import _qualify_task_key, session_cwd_key

        read = _qualify_task_key(str(session_cwd_key(raw) or "default"))
        fill = _qualify_task_key(str(raw or "default"))
        return read == fill
    except Exception as exc:  # noqa: BLE001 -- guarded core import
        logger.debug("memtrace rail: session key seam unreadable (%s)", _brief(exc))
        return False


def _wrapper_rescue_cwd(raw: str, key: str) -> tuple[str, bool]:
    """The cwd the core's file-ops wrapper rescue supplies at the cold chain's
    config-fallback step, and whether that state is PROVEN.

    When the live env is gone but a cached ``ShellFileOperations`` wrapper
    survives, ``_get_file_ops`` rescues the wrapper's cwd snapshot FILL-ONLY into
    the (absent) session record before cold-creating -- so the native search
    resolves in the wrapper's workspace, not the config default (Vera t_37a220f9
    finding 2: the candidate sent/spawned in the config default A where the real
    core restored the seeded B). ``("", True)``: no wrapper or nothing rescuable
    -> the config default stands. ``("", False)``: the wrapper state is present
    but unreadable -> abstain; it can still supply another base.

    The rescue is tag-eligible on the new core (the wrapper env's ``env_type``
    must be among ``_planned_backends``) and ungated on the older core, mirrored
    here per shape, and authoritative only when its fill-only write reaches the
    record the cold creation reads (``_rescue_fill_is_effective``). The file-ops
    module differs by core (``tools.builtin.files.tool`` vs ``tools.file_tools``);
    neither importable is the synthetic no-wrapper case.
    """
    try:
        try:
            from tools.builtin.files import tool as files_tool
            gated = True
        except ImportError:
            from tools import file_tools as files_tool
            gated = False
    except ImportError:
        return "", True  # no file-ops seam (synthetic core): nothing to rescue
    except Exception as exc:  # noqa: BLE001 -- guarded core import
        logger.debug("memtrace rail: file-ops seam unreadable (%s)", _brief(exc))
        return "", False
    try:
        wrapper = files_tool._file_ops_cache.get(key)
        if wrapper is None:
            return "", True
        if gated:
            tag = getattr(getattr(wrapper, "env", None), "env_type", None)
            from tools import terminal_tool

            planned = getattr(terminal_tool, "_planned_backends", None)
            # A displaced wrapper holds another backend's directory: the core
            # refuses to rescue it (``old_tag not in backends``).
            if callable(planned) and isinstance(tag, str) and tag not in planned(raw):
                return "", True
        cwd = getattr(wrapper, "cwd", None)
        if isinstance(cwd, str) and cwd.strip():
            # The rescued snapshot only reaches the search when the core's
            # fill-only write lands on the key the cold creation reads.
            if not _rescue_fill_is_effective(raw):
                return "", False
            return cwd, True
        return "", True
    except Exception as exc:  # noqa: BLE001 -- seam present, read failed
        logger.debug("memtrace rail: wrapper rescue lookup failed (%s)", _brief(exc))
        return "", False


def _proven_base(base: str) -> bool:
    """True when *base* is an absolute, enterable directory whose LITERAL and
    NATIVELY-RESOLVED spellings identify the same physical directory.

    The native search enters an absolute base through a bash ``cd``, which
    resolves ``..`` LOGICALLY (``A/link/..`` is the parent of the literal path
    ``A``); the router spawn enters it through ``Popen(cwd=)``, which resolves
    symlinks PHYSICALLY (the same spelling is ``B``, the link target's parent).
    When the two resolutions name different directories the spelling is
    ambiguous -- a Rail deny would answer for a workspace the search never
    entered -- so abstain before any router contact (Vera t_5fa3133e finding 1).
    A ``~/chosen`` base is entered LITERALLY by the router spawn (relative to the
    firing directory) while the native local backend expands the home, so the two
    identify different directories; a relative or ``~``-prefixed base is
    ambiguous as well (Vera t_6f1a2bc8 finding 3). Trailing whitespace on a valid
    absolute path is identity and is never trimmed (comment 472 case 1).
    """
    if not (os.path.isabs(base) and backend.cwd_enterable(base)):
        return False
    return os.path.realpath(base) == os.path.realpath(os.path.normpath(base))


def native_search_cwd(task_id: str = "") -> str:
    """Proven native EFFECTIVE workspace for a ``search_files`` call, ``""`` when
    unproven -- the caller abstains with zero router contact rather than
    substituting a wrong-workspace result (Vera t_37a220f9: "proven effective
    workspace or abstain"; consolidated further by Vera t_6f1a2bc8: one
    effective-local-workspace-or-abstain invariant, no precedence patching).

    Route only from state the core's own file-tool resolver would use for THIS
    call, and prove every step:

    1. the live env's cwd when the core reuses a cached env -- the native file
       tool's own lookup keys (``_lookup_active_env(key, None, backends)`` on the
       new core, the ungated legacy ``_active_environments[key]`` read on the
       older core), with the reused object's OWN backend tag proven local (a
       configured-local plan proves nothing about an inherited docker-tagged
       object: findings 2 and 4) and its cwd naming a workspace: a present
       object that is untagged or carries an empty cwd proves nothing either, so
       it abstains instead of falling through to the cold chain (Vera t_5fa3133e
       finding 3);
    2. else the cold chain ``overrides["cwd"] -> session record -> config["cwd"]``
       (``tools/builtin/files/tool.py``), keyed by the CORE-normalized task id:
       the callback's supported empty value collapses to ``"default"`` exactly as
       ``_get_file_ops`` normalizes it (Vera t_37a220f9 finding 3). A PRESENT
       override wins over both lower-priority bases exactly as the core's
       truthiness chain honors it -- any truthy value, whitespace and PathLikes
       included -- and is routed only when proven: Rail proves strings, so a
       truthy non-str override abstains instead of falling through (Vera
       t_5fa3133e finding 2; Vera t_452aa798 finding 2);
    3. at the config fallback, the file-ops wrapper rescue is authoritative only
       when its fill-only write reaches the record the cold creation reads
       (Vera t_37a220f9 finding 2, t_6f1a2bc8 finding 1);
    4. every resolved base must be absolute, enterable, and identify the SAME
       physical directory under both the native resolver's logical ``..`` and the
       spawn's physical symlink resolution (``_proven_base``): a removed,
       ambiguously spelled, or symlink-``..``-escaped workspace makes the native
       search report its own result, and a Rail deny from an unrelated fallback
       spawn must not mask it (Vera t_7d60d312 finding 2, t_6f1a2bc8 finding 3,
       t_5fa3133e finding 1).

    Anything unproven abstains: no router contact, no synthetic deny. Never the
    adapter process cwd, which on a multi-directory host is an unrelated
    workspace (Vera t_5822103d finding 2).
    """
    raw = task_id or "default"
    key = _container_task_key(raw)
    base, tag, proven = _live_env(raw, key)
    if not proven:
        return ""
    if base:
        # Reuse path: prove the reused object's locality and a canonical base.
        if tag not in backend.LOCAL_BACKEND_ENV_TYPES:
            return ""
        return base if _proven_base(base) else ""
    override, override_present, override_proven = _override_cwd(raw)
    if override_present:
        # The core's cold chain gives a PRESENT override (any truthy value,
        # whitespace and PathLikes included) priority over the session and
        # config bases. Rail proves only strings: route a proven str override
        # when ``_proven_base`` confirms it; abstain otherwise -- never fall
        # through to a lower-priority base the search never reaches (Vera
        # t_5fa3133e finding 2: a whitespace-only override read as "no
        # override" denied for the config workspace while the search ran in
        # the override's; Vera t_452aa798 finding 2: a truthy PathLike
        # override read as absent denied for the session/config workspace
        # while the native search resolved the Path's).
        return override if override_proven and _proven_base(override) else ""
    base = _session_cwd(raw)
    if not base:
        rescued, rescue_proven = _wrapper_rescue_cwd(raw, key)
        if not rescue_proven:
            return ""
        base = rescued or _config_cwd()
    return base if base and _proven_base(base) else ""


def resolve_cwd(args: Any, task_id: str = "") -> str:
    """Trusted cwd for scope resolution, anchored like the native terminal tool.

    - explicit absolute ``workdir``: trusted as given (operator intent);
    - explicit relative ``workdir``: anchored against the session's recorded cwd
      (the persistent shell a relative path resolves in natively); with no
      session record the base is ambiguous, so ``""`` (skip, fail open) -- never
      guessed against the process cwd, which on remote/isolated backends can be
      an unrelated machine directory;
    - no ``workdir``: the session's recorded cwd, else the process cwd (the
      local-backend default; non-local backends are a documented limitation).
    """
    session_cwd = _session_cwd(task_id)
    if isinstance(args, dict):
        workdir = args.get("workdir")
        if isinstance(workdir, str) and workdir.strip():
            workdir = workdir.strip()
            if os.path.isabs(workdir):
                return workdir
            if session_cwd and os.path.isabs(session_cwd):
                return os.path.normpath(os.path.join(session_cwd, workdir))
            return ""
    if session_cwd:
        return session_cwd
    try:
        return os.getcwd()
    except OSError:
        return ""


def make_pre_tool_call_handler() -> Callable[..., dict[str, Any] | None]:
    """Build the Rail pre_tool_call callback (stateless; no retry logic --
    identical-denied-call loops stay bounded by Hermes' native guardrails)."""

    def _pre_tool_call(**kwargs: Any) -> dict[str, Any] | None:
        try:
            tool_name = str(kwargs.get("tool_name") or "")
            args = kwargs.get("args")
            command = pregate.forwarded_command(tool_name, args)
            if command is None:
                return None
            # Locality gate: the router resolves its index store from the attempt
            # cwd on THIS machine, so only a demonstrably local backend is
            # forwarded; unknown/non-local passes through without a graph lookup.
            task_id = str(kwargs.get("task_id") or "")
            # The core normalizes the callback's supported empty task value to
            # "default" (``_get_file_ops``: ``task_id or "default"``); the
            # native-search branch resolves locality, live, override and session
            # state under that SAME identity, so an empty task id reads the
            # default-task record the native search really uses (Vera t_37a220f9
            # finding 3). The terminal route keeps its inherited anchoring.
            raw_task = task_id or "default"
            if not backend.is_local_backend(raw_task):
                return None
            # A native search anchors to the Hermes trusted base (the effective
            # workspace the search really runs in), never the adapter process
            # cwd; the terminal path keeps its inherited
            # workdir/session/process anchoring.
            is_native_search = tool_name == pregate.NATIVE_SEARCH_TOOL
            cwd = (
                native_search_cwd(raw_task)
                if is_native_search
                else resolve_cwd(args, task_id)
            )
            if not cwd:
                return None
            payload = translate.build_route_payload(
                command=command,
                cwd=cwd,
                session_id=str(kwargs.get("session_id") or ""),
            )
            # One contract with the spawn: a native search answers only from its
            # proven base. If that base is gone or unenterable by the time the
            # client spawns, abstain (fail open) rather than emitting a deny from
            # an unrelated fallback directory -- the native search reports its own
            # cwd error there (Vera t_2a0fbccd finding 2).
            outcome = route_client.call_route(payload, strict_cwd=is_native_search)
            if outcome.fail_open:
                logger.debug("memtrace rail fail-open: %s", outcome.error)
                return None
            directive = translate.directive_from_decision(outcome.decision)
            if directive is not None:
                logger.debug("memtrace rail block for terminal command")
            return directive
        except Exception as exc:  # noqa: BLE001 -- fail open on any adapter error
            logger.debug("memtrace rail adapter error: %s", _brief(exc))
            return None

    return _pre_tool_call