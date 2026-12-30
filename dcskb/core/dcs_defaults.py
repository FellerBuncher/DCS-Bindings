"""Read the *default* bindings shipped with DCS.

User diff.lua files only record changes, so without the defaults a kneeboard
would miss everything the player never had to rebind. The default profiles are
real Lua programs; they are executed with ``lupa`` inside an environment that
exposes no file, OS or module access.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import luatable

try:
    # DCS runs Lua 5.1; newer interpreters reject some of its string escapes.
    from lupa import lua51 as lupa
    LuaRuntime = lupa.LuaRuntime
except ImportError:  # pragma: no cover - optional dependency
    lupa = None
    LuaRuntime = None

# Builds a restricted environment. Unknown globals (iCommand..., device tables)
# resolve to an inert "dummy" value because only names, categories and key
# combos are needed.
_BOOTSTRAP = r"""
local read_file, defaults_for, profile_folder = ...
local load, setfenv, pcall, error = load, setfenv, pcall, error
local loadstring = loadstring
local setmetatable, type, pairs, ipairs, tostring, tonumber = setmetatable, type, pairs, ipairs, tostring, tonumber
local tinsert, tremove = table.insert, table.remove
local unpack = unpack or table.unpack

local dummy
local mt = {}
mt.__index = function() return dummy end
mt.__newindex = function() end
mt.__call = function() return dummy end
for _, op in ipairs({"__add","__sub","__mul","__div","__mod","__pow","__unm","__concat"}) do
    mt[op] = function() return dummy end
end
dummy = setmetatable({}, mt)

local function copy(t) local r = {} for k, v in pairs(t) do r[k] = v end return r end

local run_file
local compile

local function make_env(device)
    local env = {
        pairs = pairs, ipairs = ipairs, type = type, tostring = tostring,
        tonumber = tonumber, select = select, next = next, unpack = unpack,
        math = copy(math), string = copy(string), table = copy(table),
    }
    env.string.dump = nil
    env._G = env
    env._ = function(s) return s end
    env.folder = profile_folder()
    -- Helpers such as join_override live in module scripts; run them in the same
    -- sandbox and ignore anything that needs the simulator.
    env.dofile = function(path)
        if type(path) ~= "string" then return dummy end
        local ok, chunk = pcall(compile, path, env)
        if ok then pcall(chunk) end
        return dummy
    end
    env.require = function() return dummy end
    env.print = function() end
    env.join = function(to, from)
        if type(from) == "table" and from ~= dummy then
            for _, v in ipairs(from) do tinsert(to, v) end
        end
        return to
    end
    env.ignore_features = function(commands, features)
        local skip = {}
        for _, f in ipairs(features) do skip[f] = true end
        for i = #commands, 1, -1 do
            for _, f in ipairs(commands[i].features or {}) do
                if skip[f] then tremove(commands, i) break end
            end
        end
    end
    env.defaultFFB = function() return {} end
    env.defaultDeviceAssignmentFor = function(name, fallback)
        local key = defaults_for(device, name, fallback)
        if key then return {{key = key}} end
        return nil
    end
    env.MultiEngineDefaultDeviceAssignmentForThrust = function()
        return env.defaultDeviceAssignmentFor("thrust"), nil, nil
    end
    env.external_profile = function(path) return run_file(path, device) end
    setmetatable(env, {__index = function() return dummy end})
    return env
end

compile = function(path, env)
    local source = read_file(path)
    if not source then error("missing file " .. path) end
    local chunk
    if setfenv then
        if source:byte(1) == 27 then error("bytecode refused") end
        chunk = assert(loadstring(source, "@" .. path))
        setfenv(chunk, env)
    else
        chunk = assert(load(source, "@" .. path, "t", env))
    end
    return chunk
end

run_file = function(path, device)
    return compile(path, make_env(device))()
end

return run_file
"""

# DefaultAssignments.lua builds tables keyed by device name.
_ASSIGNMENTS = "Scripts/Input/DefaultAssignments.lua"


def template_name(device_name: str) -> str:
    return re.sub(r"\s*\{[^}]*\}$", "", device_name)


class DcsDefaults:
    def __init__(self, install_dir: Path):
        if LuaRuntime is None:
            raise RuntimeError("lupa is not installed")
        self.root = Path(install_dir).resolve()
        self.lua = LuaRuntime(unpack_returned_tuples=True, register_eval=False,
                              register_builtins=False,
                              attribute_filter=self._deny_attributes)
        self._folder: Path | None = None
        self._cache: dict = {}
        self._profiles: dict[str, Path] | None = None
        self._assignments = None
        self._run = self.lua.execute(_BOOTSTRAP, self._read, self._default_key,
                                     self._profile_folder)

    @staticmethod
    def _deny_attributes(obj, name, is_setting):
        raise AttributeError("Python attributes are not reachable from DCS scripts")

    def _read(self, path: str) -> str | None:
        """Only files inside the DCS install may be read."""
        path = str(path)
        candidate = Path(path)
        bases = [candidate] if candidate.is_absolute() else [
            self.root / path, (self._folder or self.root) / path]
        for item in bases:
            item = item.resolve()
            if item.is_relative_to(self.root) and item.is_file():
                text = item.read_text(encoding="utf-8", errors="replace").lstrip("﻿")
                return None if text.startswith("\x1b") else text
        return None

    def _profile_folder(self) -> str:
        return (self._folder or self.root).as_posix() + "/"

    # -- default assignment heuristics -------------------------------------
    def _load_assignments(self):
        if self._assignments is None:
            try:
                self._assignments = self._run(_ASSIGNMENTS, "") or {}
            except Exception:  # keep going with the generic table
                self._assignments = {}
        return self._assignments

    def _default_key(self, device: str, name: str, fallback):
        generic = {"pitch": "JOY_Y", "roll": "JOY_X", "rudder": "JOY_RZ",
                   "thrust": "JOY_Z", "fire": "JOY_BTN1"}
        lower = device.lower()
        table = self._load_assignments()
        entry = None
        try:
            entry = table[device] if device else None
        except (KeyError, TypeError):
            entry = None
        if entry is None:
            if any(w in lower for w in ("throttle", "rudder", "pedals", "mfd", "ufc", "panel")):
                return None
            return generic.get(name, fallback)
        value = entry[name]
        if value is None:
            return fallback
        key = value if isinstance(value, str) else value["key"]
        return None if key in (None, "NIL") else key

    # -- profile discovery ---------------------------------------------------
    def profiles(self) -> dict[str, Path]:
        """Lower-cased Saved Games input folder name -> profile folder in the install."""
        if self._profiles is not None:
            return self._profiles
        found: dict[str, Path] = {}
        for pattern in ("Mods/aircraft/*", "CoreMods/aircraft/*"):
            for mod in self.root.glob(pattern):
                entry = mod / "entry.lua"
                if not entry.is_file():
                    continue
                keys = _input_profile_keys(entry.read_text(encoding="utf-8", errors="replace"))
                dirs = [p for p in (mod / "Input").glob("*") if (p / "joystick").is_dir()]
                if (mod / "Input" / "joystick").is_dir():
                    dirs = [mod / "Input"]
                for folder in dirs:
                    names = {folder.name}
                    name_file = folder / "name.lua"
                    if name_file.is_file():
                        match = re.search(r"return\s*_?\(?\s*[\"']([^\"']+)",
                                          name_file.read_text(encoding="utf-8", errors="replace"))
                        if match:
                            names.add(match.group(1))
                    for key, rel in keys.items():
                        if rel.lower() == folder.name.lower() or (folder.name == "Input" and not rel):
                            names.add(key)
                    for name in names:
                        if name != "Input":
                            found.setdefault(sanitize_unit_name(name).lower(), folder)
        self._profiles = found
        return found

    def bindings(self, input_folder: str, device_key: str) -> tuple[list, list, dict] | None:
        """(key commands, axis commands, template diff) for one aircraft and device.

        As in DCS, the template diff applies only when the player has no diff of
        their own: a user diff is relative to the base profile and replaces it.
        """
        profile = self.profiles().get(input_folder.lower())
        if profile is None:
            return None
        folder = profile / "joystick"
        name = template_name(device_key)
        cache_key = (str(folder), name)
        if cache_key in self._cache:
            return self._cache[cache_key]

        source = folder / f"{name}.lua"
        if not source.is_file():
            source = folder / "default.lua"
        if not source.is_file():
            return None
        self._folder = folder
        try:
            table = self._run(str(source), name)
        except Exception as exc:
            reason = (str(exc).splitlines() or [type(exc).__name__])[0]
            raise RuntimeError(f"{source.name}: {reason}") from exc

        template: dict = {}
        diff_file = folder / f"{name}.diff.lua"
        if diff_file.is_file():
            try:
                template = luatable.load_file(diff_file)
            except luatable.LuaParseError:
                template = {}
        self._cache[cache_key] = result = (_commands(table, "keyCommands"),
                                           _commands(table, "axisCommands"), template)
        return result


def sanitize_unit_name(name: str) -> str:
    return re.sub(r'[*/?<>|\\:"]', "", name)


def _input_profile_keys(entry_text: str) -> dict[str, str]:
    """{'FA-18C_hornet': 'FA-18C', ...} from the InputProfiles block of entry.lua."""
    block = re.search(r"InputProfiles\s*=\s*\{(.*?)\}", entry_text, re.DOTALL)
    if not block:
        return {}
    variables = dict(re.findall(r"local\s+(\w+)\s*=\s*[\"']([^\"']+)[\"']", entry_text))
    keys = {}
    pattern = re.compile(
        r"\[\s*([^\]]+?)\s*\]\s*=\s*current_mod_path\s*\.\.\s*[\"']/?Input/?([^\"']*)[\"']"
        r"(?:\s*\.\.\s*(\w+))?")
    for raw_key, rel, rel_var in pattern.findall(block.group(1)):
        parts = []
        for piece in raw_key.split(".."):
            piece = piece.strip()
            parts.append(piece[1:-1] if piece[:1] in "\"'" else variables.get(piece, ""))
        rel = (rel + variables.get(rel_var, "")).strip("/")
        if all(parts):
            keys["".join(parts)] = rel
    return keys


def _commands(table, field: str) -> list[dict]:
    result: list[dict] = []
    if table is None or table[field] is None:
        return result
    for command in table[field].values():
        if lupa.lua_type(command) != "table":
            continue
        name = command["name"]
        if not isinstance(name, str):
            continue
        category = command["category"]
        if lupa.lua_type(category) == "table":
            categories = [c for c in category.values() if isinstance(c, str)]
            category = category[1]
        else:
            categories = [category] if isinstance(category, str) else []
        combos = []
        if lupa.lua_type(command["combos"]) == "table":
            for combo in command["combos"].values():
                key = combo["key"]
                if not isinstance(key, str):
                    continue
                reformers = []
                if lupa.lua_type(combo["reformers"]) == "table":
                    reformers = [r for r in combo["reformers"].values() if isinstance(r, str)]
                combos.append({"key": key, "reformers": tuple(reformers)})
        result.append({"name": name,
                       "category": category if isinstance(category, str) else "",
                       "categories": categories,
                       "combos": combos})
    return result
