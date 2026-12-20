"""网页云异环资源静态回归；仅用标准库，不导入 MaaFW、不访问网络或桌面。"""

import ast
from copy import deepcopy
import json
from pathlib import Path
import re
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, mock_open

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
PIPELINE = ASSETS / "resource/base/pipeline"
WEB_PIPELINE = PIPELINE / "CloudGame/CloudGameWeb.json"
WEB_OPTIONS = ASSETS / "resource/tasks/CloudGameWeb.json"
LANGUAGES = ("zh_cn", "zh_tw", "en_us", "ja_jp", "ko_kr")
OPTIONS = (
    "CloudWebAutoQueue",
    "CloudWebLoginTimeout",
    "CloudWebQueueTimeout",
    "CloudWebFullscreen",
)
PUBLIC_REFERENCES = {
    "InWorld",
    "SceneClickBlankToExit",
    "SceneClickCloseButton",
    "SceneLoadingType1",
    "SceneLoadingType2",
}
_JSON_TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*[\s\S]*?\*/')
_TRAILING_COMMA = re.compile(r'"(?:\\.|[^"\\])*"|,(?=\s*[}\]])')
_PLACEHOLDER = re.compile(r"%[-+#0 ]*\d*(?:\.\d+)?([sdif])")


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key: " + key)
        result[key] = value
    return result


def _load(path, *, unique=True):
    """保留字符串中的 URL/注释文本，只移除 JSONC 注释和尾逗号。"""
    text = path.read_text(encoding="utf-8-sig")
    text = _JSON_TOKEN.sub(
        lambda match: match[0] if match[0].startswith('"') else "", text
    )
    text = _TRAILING_COMMA.sub(
        lambda match: match[0] if match[0].startswith('"') else "", text
    )
    return json.loads(text, object_pairs_hook=_unique_pairs if unique else dict)


def _walk(value):
    yield value
    if isinstance(value, dict):
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def _node_references(value):
    for item in _walk(value):
        if not isinstance(item, dict):
            continue
        for field in ("next", "on_error", "all_of", "any_of"):
            for reference in item.get(field, []):
                if isinstance(reference, str):
                    yield re.sub(r"^(?:\[[^\]]+\])+", "", reference)


def _assignments(path):
    values = {}
    for node in ast.parse(path.read_text(encoding="utf-8-sig")).body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    values[target.id] = node.value.value
    return values


class WebAssetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.interface = _load(ASSETS / "interface.json")
        cls.pipeline = _load(WEB_PIPELINE)
        cls.options_file = _load(WEB_OPTIONS)
        cls.controller = next(
            item
            for item in cls.interface["controller"]
            if item["name"] == "CloudGame-Web"
        )
        cls.pretask = next(
            item
            for item in cls.interface["pretask"]
            if item["name"] == "CloudGameWebLaunch"
        )

    def test_controller_only_matches_validated_handoff_window(self):
        self.assertEqual(self.controller["type"], "Win32")
        self.assertEqual(self.controller["display_short_side"], 720)
        self.assertEqual(
            self.controller["win32"],
            {
                "class_regex": "^Chrome_WidgetWin_1$",
                "window_regex": "^MaaNTE 云异环 - 已就绪$",
                "screencap": "PrintWindow",
                "mouse": "Seize",
                "keyboard": "Seize",
            },
        )
        pattern = re.compile(self.controller["win32"]["window_regex"])
        for title in (
            "异环云游戏",
            "云异环",
            "MaaNTE 云异环 - 已就绪 - Chrome",
            "Other Cloud NTE",
        ):
            self.assertIsNone(pattern.fullmatch(title), title)

    def test_native_cloud_controller_is_unchanged(self):
        native = next(
            item
            for item in self.interface["controller"]
            if item["name"] == "CloudGame-Front"
        )
        self.assertEqual(
            native,
            {
                "name": "CloudGame-Front",
                "type": "Win32",
                "permission_required": True,
                "win32": {
                    "class_regex": "Qt.*",
                    "window_regex": r"^\s*(云.*?异环)\s*$",
                    "screencap": "FramePool",
                    "mouse": "Seize",
                    "keyboard": "Seize",
                },
            },
        )
        names = [item["name"] for item in self.interface["controller"]]
        self.assertEqual(len(names), len(set(names)))

    def test_startup_exists_only_as_controller_scoped_pretask(self):
        self.assertEqual(self.pretask["controller"], ["CloudGame-Web"])
        self.assertEqual(self.pretask["exec"], "python")
        self.assertEqual(self.pretask["args"], ["../agent/cloud_web_pretask.py"])
        self.assertEqual(self.pretask["option"], list(OPTIONS))
        self.assertTrue((ASSETS / self.pretask["args"][0]).resolve().is_file())
        self.assertEqual(self.options_file["task"], [])
        self.assertEqual(set(self.options_file["option"]), set(OPTIONS))
        self.assertEqual(
            self.interface["import"].count("resource/tasks/CloudGameWeb.json"), 1
        )
        self.assertNotIn("resource/tasks/CloudGame.json", self.interface["import"])

    def test_upstream_imports_and_task_controller_allowlists_are_preserved(self):
        imports = self.interface["import"]
        for path in imports:
            self.assertTrue((ASSETS / path).is_file(), path)
        for name in ("PickWallet", "NewVolleyball"):
            self.assertIn("resource/tasks/" + name + ".json", imports)
        self.assertIn(
            "WorldExplore", {group["name"] for group in self.interface["group"]}
        )
        for path in (ASSETS / "resource/tasks").rglob("*.json"):
            if path == WEB_OPTIONS:
                continue
            for item in _walk(_load(path, unique=False)):
                if isinstance(item, dict) and "controller" in item:
                    self.assertNotIn("CloudGame-Web", item["controller"], path)

    def test_pipeline_has_no_native_cloud_nodes_or_assets(self):
        self.assertTrue(all(name.startswith("CloudWeb") for name in self.pipeline))
        self.assertFalse((ASSETS / "resource/tasks/CloudGame.json").exists())
        self.assertFalse((PIPELINE / "CloudGame/CloudGame.json").exists())
        self.assertFalse((ASSETS / "resource/base/image/CloudGame").exists())
        self.assertNotIn("CloudWebManualEnterNotice", self.pipeline)
        for value in _walk(self.pipeline):
            if isinstance(value, str):
                self.assertNotIn("CloudGameGameLogin", value)
                self.assertNotIn("CloudGameInWorld", value)
                self.assertFalse(value.startswith("__ScenePrivate"), value)
        external = set(_node_references(self.pipeline)) - self.pipeline.keys()
        self.assertEqual(external, PUBLIC_REFERENCES)
        definitions = set()
        for path in PIPELINE.rglob("*.json"):
            definitions.update(_load(path, unique=False))
        self.assertFalse(set(_node_references(self.pipeline)) - definitions)

    def test_templates_exist_and_login_recognition_is_independent(self):
        for item in _walk(self.pipeline):
            if not isinstance(item, dict) or "template" not in item:
                continue
            templates = item["template"]
            for template in [templates] if isinstance(templates, str) else templates:
                self.assertTrue(template.startswith("Common/"), template)
                self.assertTrue(
                    (ASSETS / "resource/base/image" / template).is_file(), template
                )
        login = self.pipeline["CloudWebWorldLoginScreen"]["recognition"]
        self.assertEqual(login["type"], "TemplateMatch")
        self.assertEqual(login["param"]["template"], "Common/Scene/Login/LoginExit.png")
        self.assertIn(
            "CloudWebWorldLoginScreen",
            set(_node_references(self.pipeline["CloudWebWorldLoginEnter"])),
        )

    def test_pipeline_timing_defaults_and_finalization_are_explicit(self):
        for name, node in self.pipeline.items():
            for field in ("rate_limit", "pre_delay", "post_delay"):
                self.assertEqual(node[field], 0, (name, field))
        self.assertEqual(self.pipeline["CloudWebQueue"]["next"], ["CloudWebWorld"])
        self.assertEqual(self.pipeline["CloudWebWorld"]["next"], ["CloudWebStartDone"])
        self.assertEqual(
            self.pipeline["CloudWebStartFailed"]["action"]["param"]["custom_action"],
            "cloud_web_fail",
        )
        self.assertEqual(
            self.pipeline["CloudWebWorldReady"]["recognition"]["param"]["all_of"],
            ["InWorld"],
        )

    def test_pretask_action_registry_matches_pipeline_without_agent_imports(self):
        source = ROOT / "agent/cloud_web_flow.py"
        tree = ast.parse(source.read_text(encoding="utf-8-sig"))
        registry = next(
            node.value
            for node in tree.body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == "ACTIONS"
                for target in node.targets
            )
        )
        registered = {ast.literal_eval(key) for key in registry.keys}
        used = {
            item["action"]["param"]["custom_action"]
            for item in self.pipeline.values()
            if "action" in item
        }
        self.assertEqual(used, registered)
        self.assertEqual(len(used), 7)
        imports = [
            node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
        ]
        self.assertNotIn("maa.agent", imports)
        for path in (ROOT / "agent/main.py", ROOT / "agent/custom/action/__init__.py"):
            self.assertNotIn("cloud_web", path.read_text(encoding="utf-8-sig"))

    def test_option_overrides_are_isolated_and_defaults_agree(self):
        options = self.options_file["option"]
        for name in OPTIONS:
            option = options[name]
            target = name + "Config"
            self.assertFalse(self.pipeline[target]["enabled"])
            overrides = (
                [option["pipeline_override"]]
                if "pipeline_override" in option
                else [case["pipeline_override"] for case in option["cases"]]
            )
            for override in overrides:
                self.assertEqual(set(override), {target})
                self.assertEqual(set(override[target]), {"attach"})
            if option["type"] == "switch":
                case = next(
                    case
                    for case in option["cases"]
                    if case["name"] == option["default_case"]
                )
                self.assertEqual(
                    case["pipeline_override"][target]["attach"],
                    self.pipeline[target]["attach"],
                )
            else:
                self.assertEqual(
                    int(option["inputs"][0]["default"]),
                    self.pipeline[target]["attach"]["minutes"],
                )
        self.assertEqual(options["CloudWebFullscreen"]["default_case"], "No")
        self.assertFalse(
            self.pipeline["CloudWebFullscreenConfig"]["attach"]["fullscreen"]
        )

    def test_timeout_validation_boundaries_and_web_specific_labels(self):
        for name, maximum in (
            ("CloudWebLoginTimeout", 120),
            ("CloudWebQueueTimeout", 1440),
        ):
            field = self.options_file["option"][name]["inputs"][0]
            self.assertEqual(field["label"], "$task_cloud_web_option_timeout_input")
            self.assertEqual(field["pipeline_type"], "int")
            pattern = re.compile(field["verify"])
            for minutes in range(maximum + 2):
                self.assertEqual(
                    bool(pattern.fullmatch(str(minutes))),
                    1 <= minutes <= maximum,
                    (name, minutes),
                )
            for invalid in ("", "-1", "1.5", "01", "1 ", "true", "Infinity"):
                self.assertIsNone(pattern.fullmatch(invalid), (name, invalid))

    def test_all_interface_translation_references_exist_in_five_languages(self):
        values = (self.controller, self.pretask, self.options_file, self.pipeline)
        references = {
            item[1:]
            for value in values
            for item in _walk(value)
            if isinstance(item, str) and item.startswith("$")
        }
        for language in LANGUAGES:
            locale = _load(ASSETS / "resource/locales/interface" / (language + ".json"))
            self.assertFalse(
                references - locale.keys(), (language, references - locale.keys())
            )
            for key in references:
                self.assertTrue(locale[key].strip(), (language, key))
            for key in (
                "pretask_cloud_web_desc",
                "task_cloud_web_option_fullscreen_desc",
            ):
                self.assertIn("16:9", locale[key])
                self.assertIn("Win32", locale[key])
            self.assertIn("2.9.0", locale["pretask_cloud_web_desc"])
            self.assertIn("1280", locale["task_cloud_web_option_fullscreen_desc"])

    def test_runtime_language_keys_and_format_placeholders_match(self):
        references = set()
        for path in (ROOT / "agent").rglob("cloud_web*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
                if (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and node.value.startswith("cloud_web.")
                ):
                    if not node.value.endswith((".", "_")):
                        references.add(node.value)
        references.update(
            "cloud_web.world_" + node["attach"]["report"]
            for node in self.pipeline.values()
            if node.get("attach", {}).get("web_action") in ("click", "esc")
        )
        reference_locale = _load(ASSETS / "resource/locales/agent/zh_cn.json")
        web_keys = {key for key in reference_locale if key.startswith("cloud_web.")}
        self.assertTrue(references)
        self.assertFalse(references - web_keys, references - web_keys)
        for language in LANGUAGES:
            locale = _load(ASSETS / "resource/locales/agent" / (language + ".json"))
            self.assertEqual(
                web_keys,
                {key for key in locale if key.startswith("cloud_web.")},
                language,
            )
            for key in web_keys:
                self.assertTrue(locale[key].strip(), (language, key))
                self.assertEqual(
                    _PLACEHOLDER.findall(locale[key]),
                    _PLACEHOLDER.findall(reference_locale[key]),
                    (language, key),
                )
            for removed in ("page_reload", "retrying", "stream_failed_final"):
                self.assertNotIn("cloud_web." + removed, locale)


class WebDistributionTests(unittest.TestCase):
    def test_only_mxu_is_upgraded_without_downgrading_maafw(self):
        build = _assignments(ROOT / "build.py")
        workflow = (ROOT / ".github/workflows/install.yml").read_text(
            encoding="utf-8-sig"
        )
        maa = re.search(r'^\s*MAA_FRAMEWORK_VERSION:\s*"([^"]+)"', workflow, re.M)[1]
        mxu = re.search(r'^\s*MXU_VERSION:\s*"([^"]+)"', workflow, re.M)[1]
        self.assertEqual(build["MAA_FRAMEWORK_VERSION"], "v5.16.1")
        self.assertEqual(maa, build["MAA_FRAMEWORK_VERSION"])
        self.assertEqual(mxu, build["MXU_VERSION"])
        self.assertGreaterEqual(tuple(map(int, mxu.lstrip("v").split("."))), (2, 9, 0))
        requirements = (
            (ROOT / "requirements.txt").read_text(encoding="utf-8-sig").splitlines()
        )
        self.assertIn("maafw==v5.16.1", requirements)

    def test_packaged_pretask_uses_bundled_python_and_relocated_script(self):
        source = ROOT / "tools/ci/install_mxu.py"
        tree = ast.parse(source.read_text(encoding="utf-8-sig"))
        function = next(
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "install_agent"
        )
        interface = deepcopy(_load(ASSETS / "interface.json"))
        other = {"name": "UnrelatedPretask", "exec": "original", "args": ["unchanged"]}
        interface["pretask"].append(deepcopy(other))
        output = mock_open()
        namespace = {
            "shutil": SimpleNamespace(copytree=Mock()),
            "working_dir": ROOT,
            "install_path": ROOT / "install-mxu",
            "load_json_with_comments": lambda path: interface,
            "sys": SimpleNamespace(platform="win32"),
            "json": json,
            "open": output,
        }
        module = ast.Module(body=[function], type_ignores=[])
        exec(compile(module, str(source), "exec"), namespace)
        namespace["install_agent"]()
        packaged = json.loads(
            "".join(call.args[0] for call in output().write.call_args_list)
        )
        pretask = next(
            item for item in packaged["pretask"] if item["name"] == "CloudGameWebLaunch"
        )
        self.assertEqual(pretask["exec"], "./python/pythonw.exe")
        self.assertEqual(pretask["args"], ["./agent/cloud_web_pretask.py"])
        self.assertEqual(packaged["pretask"][-1], other)


if __name__ == "__main__":
    unittest.main()
