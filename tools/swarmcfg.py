"""Shared configuration for the swarm tools.

Reads swarm.json from $SWARM_CONFIG, ./swarm.json, or the repository root, in that order. Every key is
optional: a missing file gives the defaults below. Copy swarm.example.json to swarm.json to start.
Nothing in the defaults points at a real machine, account or path.
"""
import json, os, re

DEFAULTS = {
    "runs_dir": "runs",
    "providers": {},
    "usage": {"window_hours": 1, "warn_fraction": 0.7, "hold_on_warning": False,
              "prices_usd_per_seat_hour": {}, "max_seat_hours_per_day_by_tier": {}, "hook_check": []},
    "roles": {},
    "jobs": {"host": "", "root": ".jobs", "allowed_cpus": None},
    "prior_work": {"cache_dir": ".cache/prior_work", "cache_ttl_hours": 12, "min_interval_seconds": {},
                   "retry_pause_seconds": 5, "retry_budget_seconds": 60,
                   "extra_github_repos": [], "extra_pr_repos": [], "statement_repos": [],
                   "audit_dirs": {"BoltonBailey/formal-conjectures-ai-review": "audits/FormalConjectures/ErdosProblems"},
                   "web_search_cmd": None,
                   "max_age_days": 3, "user_agent": "mining-science-prior-work/0.1 (+https://github.com/rolottr/mining-science-erdos-swarm)"},
    "banned_models": [],
}


PLACEHOLDER = re.compile(r"<[^>]*>|^MODEL-NAME$|^PROVIDER/MODEL$")

# Model family from a model name. One CLI can run several families (agy runs Gemini and Claude models; opencode
# runs anything as provider/model), so the cross-family rule looks at the model first. Each pattern is matched
# at the start of a `/`-separated segment of the lowercased name, e.g. anthropic/claude-x#high or claude-x.
MODEL_FAMILIES = [
    ("anthropic", r"anthropic$|claude"),
    ("openai", r"openai$|gpt|chatgpt|codex|o[1-9](?:$|[-_.])"),
    ("google", r"google$|gemini|gemma"),
    ("zhipu", r"zhipu|glm"),
    ("deepseek", r"deepseek"),
    ("alibaba", r"alibaba|qwen"),
    ("meta", r"meta$|meta-llama|llama"),
    ("mistral", r"mistral|codestral|devstral|magistral"),
    ("xai", r"xai$|x-ai$|grok"),
    ("moonshot", r"moonshot|kimi"),
]


def model_family(model):
    """The family a model name shows, or None if it shows none (placeholders, unknown names)."""
    if not model or PLACEHOLDER.search(model):
        return None
    for seg in model.lower().split("/"):
        for fam, pat in MODEL_FAMILIES:
            if re.match(pat, seg):
                return fam
    return None


def family_of(model, role=None, provider=None, provider_name=""):
    """Family of a seat, lowercased: the role's "family" (when the role's own model is used), else what the model
    name shows, else the provider's "family", else the provider's name."""
    fam = (role or {}).get("family") or model_family(model) or (provider or {}).get("family") or provider_name
    return str(fam).strip().lower()


def resolve(cfg, role=None, provider=None, model=None, effort=None):
    """Resolve a seat's provider, model, effort, tier and family from a named role and/or explicit values.
    Explicit --model and --effort override the role; an explicit provider must match the role's.
    Returns (dict, None) or (None, error message)."""
    r = {}
    if role:
        roles = {k: v for k, v in cfg.get("roles", {}).items() if isinstance(v, dict)}
        r = roles.get(role)
        if r is None:
            return None, "unknown role %r; defined: %s" % (role, ", ".join(sorted(roles)) or "none")
        if provider and provider != r.get("provider"):
            return None, "role %s uses provider %s, not %s" % (role, r.get("provider"), provider)
    prov_name = provider or r.get("provider")
    if not prov_name:
        return None, "give --provider or --role"
    prov = cfg.get("providers", {}).get(prov_name)
    if prov is None:
        return None, "unknown provider %r; defined: %s" % (prov_name, ", ".join(cfg.get("providers", {})) or "none (copy swarm.example.json to swarm.json)")
    out = {"role": role, "provider": prov_name,
           "model": model or r.get("model") or prov.get("model", ""),
           "effort": effort or r.get("effort") or prov.get("effort", ""),
           "tier": r.get("tier", prov.get("tier"))}
    # a role's family describes the role's model: an explicit --model is judged by its own name
    out["family"] = family_of(out["model"], None if model else r, prov, prov_name)
    if out["model"] and PLACEHOLDER.search(out["model"]):
        where = ("roles.%s.model" % role) if role and r.get("model") and not model else ("providers.%s.model" % prov_name)
        return None, "model %r is a placeholder; set %s in swarm.json" % (out["model"], where)
    if any("{effort}" in x for x in prov.get("cmd", []) if isinstance(x, str)) and not out["effort"]:
        return None, "provider %s needs an effort (set --effort, the role's effort or providers.%s.effort)" % (prov_name, prov_name)
    return out, None


def _merge(base, over):
    out = dict(base)
    for k, v in (over or {}).items():
        out[k] = _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


def config_path():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for p in (os.environ.get("SWARM_CONFIG"), "swarm.json", os.path.join(here, "swarm.json")):
        if p and os.path.isfile(p):
            return p
    return None


def load(path=None):
    p = path or config_path()
    if not p:
        cfg = _merge(DEFAULTS, {})
        cfg["_config_dir"] = os.getcwd()
        return cfg
    with open(p, encoding="utf-8") as f:
        cfg = _merge(DEFAULTS, json.load(f))
    cfg["_config_dir"] = os.path.dirname(os.path.abspath(p))
    return cfg


def resolve_path(path, base_dir=None):
    """Expand ~ and $VARS; if relative and base_dir is given, resolve relative to base_dir."""
    p = expand(path)
    if p and base_dir and not os.path.isabs(p):
        return os.path.normpath(os.path.join(base_dir, p))
    return p


if __name__ == "__main__":
    print(__doc__.strip())


def expand(path):
    """Expand ~ and $VARS; relative paths stay relative to the working directory."""
    return os.path.expandvars(os.path.expanduser(path)) if path else path
