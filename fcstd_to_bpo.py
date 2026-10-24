#!/usr/bin/env python3

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

IDENTITY = [0, 0, 0, 1, 0, 0, 0]
SYMBOL_PATTERN = re.compile(
    r'^\s*(item|coitem|process|coprocess)\s+"([^"]+)"\s*\{', re.MULTILINE
)


def sha256_file(path):
    hasher = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def hash_filename(digest):
    return f"{digest[:8]}.brp"


def convert_placement(placement):
    qx, qy, qz, qw, tx, ty, tz = map(float, placement)
    return [qx, qy, qz, qw, tx / 1000.0, ty / 1000.0, tz / 1000.0]


def sort_by_order(values, preferred_order):
    order = {value: i for i, value in enumerate(preferred_order)}
    return sorted(values, key=lambda value: order.get(value, len(order)))


def get_symbol_order(path):
    path = Path(path)
    if not path.is_file():
        return []
    return [name for _, name in SYMBOL_PATTERN.findall(path.read_text())]


class Converter:
    def __init__(self, fcstd, output, module_name, root_name, cyanotype, brepkit):
        self.fcstd = Path(fcstd)
        self.output = Path(output)
        self.module_name = module_name
        self.root_name = root_name
        self.cyanotype = cyanotype
        self.brepkit = brepkit
        self.main_file = self.output / f"{root_name}.bpo"

        self.cache = None
        self.hash_to_file = {}
        self.ext_lookup = {}
        self.catalog = {}
        self.hash_to_symbol = {}

    def run(self):
        if not self.fcstd.is_file():
            raise FileNotFoundError(self.fcstd)

        self.output.mkdir(parents=True, exist_ok=True)
        (self.output / "artifact").mkdir(parents=True, exist_ok=True)

        current_catalog = self._get_current_catalog()
        self.hash_to_file = self._get_hash_to_file(current_catalog)

        bpo_files = list(self.output.rglob("*.bpo"))
        current_order = {str(path): get_symbol_order(path) for path in bpo_files}
        self.ext_lookup = self._get_ext_lookup(bpo_files)

        with tempfile.TemporaryDirectory() as tmp:
            self.cache = Path(tmp)
            with zipfile.ZipFile(self.fcstd) as archive:
                archive.extractall(self.cache)
            (self.cache / "artifact").mkdir()

            self.catalog = self._get_catalog()
            hash_to_keys = self._get_hash_to_keys()
            self.hash_to_symbol = {
                digest: min(keys) for digest, keys in hash_to_keys.items()
            }
            all_symbols = self._get_all_symbols()

            self.catalog[self.root_name] = self._construct_root()
            self._write_bpo_files(all_symbols, current_order)
            self._copy_artifacts()

    def _run(self, args, **kwargs):
        return subprocess.run(args, check=True, **kwargs)

    def _get_current_catalog(self):
        self._run([self.cyanotype, "commit"], cwd=self.output)
        self._run([self.cyanotype, "export"], cwd=self.output)
        with open(self.output / "catalog.json") as f:
            return json.load(f)

    @staticmethod
    def _get_hash_to_file(catalog):
        result = {}
        for symbol in catalog["symbols"].values():
            content = symbol.get("content") or {}
            for artifact in content.get("artifacts", []):
                result[artifact["digest"]] = artifact["filename"]
        return result

    def _get_ext_lookup(self, bpo_files):
        lookup = {}
        for path in bpo_files:
            result = self._run(
                [self.cyanotype, "symbol", "list", str(path)],
                capture_output=True,
                text=True,
            )
            for line in result.stdout.splitlines():
                if not line:
                    continue
                _, name, ext = line.split(" ")
                lookup[ext] = (str(path), name)
        return lookup

    @staticmethod
    def _name(obj):
        return obj.attrib["name"]

    @staticmethod
    def _label(obj):
        value = obj.find("./Properties/Property[@name='Label']/String")
        return value.get("value") if value is not None else None

    @staticmethod
    def _shape(obj):
        value = obj.find("./Properties/Property[@name='Shape']/Part")
        return value.get("file") if value is not None else None

    @staticmethod
    def _placement(obj):
        value = obj.find(
            "./Properties/Property[@name='Placement']/PropertyPlacement"
        )
        if value is None:
            return IDENTITY.copy()
        return [value.get(k) for k in ("Q0", "Q1", "Q2", "Q3", "Px", "Py", "Pz")]

    @staticmethod
    def _links(obj):
        return [
            link.attrib["value"]
            for link in obj.findall(
                "./Properties/Property[@name='Group']/LinkList/Link"
            )
            if "value" in link.attrib
        ]

    @staticmethod
    def _base(obj):
        value = obj.find("./Properties/Property[@name='Base']/Link")
        return value.attrib["value"]

    def _type(self, obj):
        extension = obj.find("./Extensions/Extension")
        if extension is None:
            return "item" if self._shape(obj) is not None else "unknown"

        extension_type = extension.get("type")
        if extension_type == "App::LinkExtensionPython":
            return "array"
        if extension_type == "App::GroupExtension":
            return "assembly"
        return "unknown"

    def _process_shape(self, shape):
        if not shape:
            return None, None, None

        source = self.cache / shape
        canonical = self.cache / "artifact" / shape
        result = self._run(
            [self.brepkit, "canonicalize", str(source), str(canonical)],
            capture_output=True,
            text=True,
        )
        digest = sha256_file(canonical)
        self.hash_to_file[digest] = shape
        return shape, digest, json.loads(result.stdout)

    def _parse_obj(self, obj):
        obj_type = self._type(obj)
        if obj_type == "unknown":
            return None

        parsed = {
            "type": obj_type,
            "name": self._name(obj),
            "label": self._label(obj),
        }
        if obj_type == "assembly":
            parsed["link"] = self._links(obj)
            return parsed

        parsed["shape"] = self._shape(obj)
        parsed["placement"] = self._placement(obj)
        parsed["file"], parsed["hash"], parsed["placement_"] = self._process_shape(
            parsed["shape"]
        )
        if obj_type == "array":
            parsed["base"] = self._base(obj)
        return parsed

    def _get_catalog(self):
        tree = ET.parse(self.cache / "Document.xml")
        objects = tree.getroot().find("./ObjectData")
        catalog = {}
        for obj in objects:
            parsed = self._parse_obj(obj)
            if parsed is not None:
                catalog[self._name(obj)] = parsed
        return catalog

    def _get_hash_to_keys(self):
        result = {}
        for key, value in self.catalog.items():
            digest = value.get("hash")
            if digest:
                result.setdefault(digest, []).append(key)
        return result

    def _get_all_symbols(self):
        items = list(self.hash_to_symbol.values())
        assemblies = [
            key for key, value in self.catalog.items() if "hash" not in value
        ]
        return items + assemblies + [self.root_name]

    def _name_from_ext(self, ext):
        return self.ext_lookup.get(f"fcstd://{ext}", ("", ext))[1]

    @staticmethod
    def _artifact_block(tag, filename):
        return f'''\n    artifact "model" {{
        filename = "{filename}"
        source = "file://artifact/{filename}"
        tag = "{tag}"
    }}
'''

    def _item_to_bpo(self, item):
        name = self._name_from_ext(item["name"])
        filename = hash_filename(item["hash"])
        return f'''item "{name}" {{
    ext = "fcstd://{item['name']}"
    label = "{item['label']}"
{self._artifact_block("model", filename)}}}
'''

    def _array_to_bpo(self, arr):
        name = self._name_from_ext(arr["name"])
        filename = hash_filename(arr["hash"])
        base_hash = self.catalog[arr["base"]]["hash"]
        base = self.hash_to_symbol[base_hash]
        return f'''item "{name}" {{
    ext = "fcstd://{arr['name']}"
    label = "{arr['label']}"
    type = "array"
{self._artifact_block("model", filename)}    from = [
        {{
            name = "{base}"
            ref = {self._name_from_ext(base)}
            qty = 1
            placement = {convert_placement(IDENTITY)}
        }}
    ]
}}
'''

    def _from_entries(self, assembly):
        entries = []
        for child in assembly["link"]:
            if child not in self.catalog:
                continue
            digest = self.catalog[child].get("hash")
            if digest:
                symbol = self.hash_to_symbol[digest]
                placement = self.catalog[child]["placement"]
            else:
                symbol = child
                placement = IDENTITY
            entries.append(f'''        {{
            name = "{child}"
            ref = {self._name_from_ext(symbol)}
            qty = 1
            placement = {convert_placement(placement)}
        }}''')
        return ",\n".join(entries)

    def _assembly_to_bpo(self, assembly):
        name = self._name_from_ext(assembly["name"])
        return f'''item "{name}" {{
    ext = "fcstd://{assembly['name']}"
    label = "{assembly['label']}"

    from = [
{self._from_entries(assembly)}
    ]
}}
'''

    def _construct_root(self):
        parent = {}
        for key, value in self.catalog.items():
            if value["type"] == "assembly":
                for child in value["link"]:
                    parent[child] = key

        def find_root(item):
            while item in parent:
                item = parent[item]
            return item

        roots = sorted({find_root(key) for key in self.catalog})
        return {
            "type": "assembly",
            "name": self.root_name,
            "label": self.root_name,
            "link": roots,
        }

    def _write_bpo_files(self, all_symbols, current_order):
        to_output = {}
        name_to_ext = {}

        for ext in all_symbols:
            path, name = self.ext_lookup.get(
                f"fcstd://{ext}", (str(self.main_file), ext)
            )
            name_to_ext[name] = ext
            to_output.setdefault(path, []).append(name)

        for path_str, names in to_output.items():
            path = Path(path_str)
            path.parent.mkdir(parents=True, exist_ok=True)
            names = sort_by_order(names, current_order.get(path_str, []))

            blocks = []
            for name in names:
                value = self.catalog[name_to_ext[name]]
                if value["type"] == "item":
                    blocks.append(self._item_to_bpo(value))
                elif value["type"] == "array":
                    blocks.append(self._array_to_bpo(value))
                elif value["type"] == "assembly":
                    blocks.append(self._assembly_to_bpo(value))

            with open(path, "w") as f:
                if path == self.main_file:
                    f.write(f'module "{self.module_name}" {{}}\n\n')
                f.write("\n".join(blocks))

    def _copy_artifacts(self):
        for digest, source_name in self.hash_to_file.items():
            source = self.cache / "artifact" / source_name
            if not source.is_file():
                continue
            shutil.copy(source, self.output / "artifact" / hash_filename(digest))


def parse_args():
    parser = argparse.ArgumentParser(
        description="Convert a FreeCAD FCStd assembly into Cyanotype BPO files."
    )
    parser.add_argument("fcstd", type=Path, help="input .FCStd file")
    parser.add_argument("output", type=Path, help="output folder")
    parser.add_argument(
        "--module", default="github.com/tychonis/pnp", help="BPO module name"
    )
    parser.add_argument("--root", default="pnp", help="synthetic root symbol name")
    parser.add_argument("--cyanotype", default="cyanotype-dev", help="cyanotype executable")
    parser.add_argument("--brepkit", default="brepkit", help="brepkit executable")
    return parser.parse_args()


def main():
    args = parse_args()
    Converter(
        args.fcstd,
        args.output,
        args.module,
        args.root,
        args.cyanotype,
        args.brepkit,
    ).run()


if __name__ == "__main__":
    main()
