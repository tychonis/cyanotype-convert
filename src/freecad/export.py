import xml.etree.ElementTree as et
import subprocess
import json
import hashlib
from pathlib import Path
import zipfile
import tempfile
import re
import shutil

module_name = "github.com/tychonis/pnp"
assm_file = "/Users/hw/workspace/lumenpnp/pnp/cad/assembly.FCStd"
output_folder = "/Users/hw/workspace/tychonis/pnp_history/ext"
root_name = "pnp"
main_file=f'{output_folder}/{root_name}.bpo'
cy = "cyanotype-dev"

FREECADEXPORT = [0.70710678, 0, 0, 0.70710678, 0, 0, 0]
IDENTITY = [0,0,0,1,0,0,0]
default_placement = IDENTITY

def get_current_catalog():
    subprocess.run([cy, "commit"], cwd=output_folder)
    subprocess.run([cy, "export"], cwd=output_folder)
    with open(Path(output_folder, "catalog.json")) as f:
        current_catalog = json.load(f)
    return current_catalog

def unzip_fcstd(path):
    tmp = Path(tempfile.mkdtemp())

    with zipfile.ZipFile(path) as z:
        z.extractall(tmp)

    return tmp

def get_hash_to_file(cat):
    hash_to_file = {}
    for _, symbol in cat['symbols'].items():
        content = symbol.get('content')
        if 'artifacts' in content:
            for art in content['artifacts']:
                hash_to_file[art['digest']] = art['filename']

    return hash_to_file

def get_symbol_order(path):
    if not Path(path).is_file():
        return []
    pattern = re.compile(
        r'^\s*(item|coitem|process|coprocess)\s+"([^"]+)"\s*\{',
        re.MULTILINE,
    )

    return pattern.findall(Path(path).read_text())

def get_ext_to_qualifier(cat):
    ext_to_qualifier = {}
    for qualifier, symbol in cat['symbols'].items():
        content = symbol.get('content')
        if 'details' in content and content['details'] is not None:
            ext = content['details'].get('ext')
            if ext:
                ext_to_qualifier[ext] = symbol.get('name')

    return ext_to_qualifier

def get_ext_lookup(bpo_files):
    ext_lookup = {}
    for filepath in bpo_files:
        result = subprocess.run([cy, "symbol", "list", str(filepath)],
                             check=True, capture_output=True, text=True)
        for line in result.stdout.split("\n"):
            if line:
                t, n, e = line.split(" ")
                ext_lookup[e] = (str(filepath), n)
    return ext_lookup

def get_name(obj):
    return obj.attrib['name']

def _get_property(obj, prop_name):
    return obj.find(f"./Properties/Property[@name='{prop_name}']")

def get_label(obj):
    label = obj.find("./Properties/Property[@name='Label']/String")
    if label is not None:
        return label.get("value")
    return None

def get_shape(obj):
    shape = obj.find("./Properties/Property[@name='Shape']/Part")
    if shape is not None:
        return shape.attrib["file"]
    return None

def get_placement(obj):
    placement = obj.find("./Properties/Property[@name='Placement']/PropertyPlacement")

    return [placement.get(k) for k in ("Q0", "Q1", "Q2", "Q3", "Px", "Py", "Pz")]

def get_links(obj):
    """Return all Link/@value entries from the Group property."""
    return [
        link.attrib["value"]
        for link in obj.findall("./Properties/Property[@name='Group']/LinkList/Link")
        if "value" in link.attrib
    ]

def sha256_from_file(path: str | Path) -> str:
    hasher = hashlib.sha256()

    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            hasher.update(chunk)

    return hasher.hexdigest()

def _process_shape(shape):
    if shape:
        file = Path(cache_folder, shape)
        output = Path(cache_folder, 'artifact', shape)
        result = subprocess.run(["brepkit", "canonicalize", file, output],
                                   check=True, capture_output=True, text=True)
        h = sha256_from_file(output)
        hash_to_file[h] = shape
        return (shape, h, json.loads(result.stdout))

def process_shape(item):
    shape = item.get('shape')
    return _process_shape(shape)

def get_type(obj):
    ext = obj.find("./Extensions/Extension")
    if ext is None:
        if get_shape(obj) is None:
            return "unknown"
        return "item"
    try:
        if ext.attrib['type'] == 'App::LinkExtensionPython':
            return "array"
        if ext.attrib['type'] == 'App::GroupExtension':
            return "assembly"
        return "unknown"
    except:
        return "unknown"

def get_base(obj):
    base = obj.find("./Properties/Property[@name='Base']/Link")
    return base.attrib['value']

def parse_item(obj):
    item = {}
    item['type'] = get_type(obj)
    item['name'] = get_name(obj)
    item['label'] = get_label(obj)
    item['shape'] = get_shape(obj)
    item['placement'] = get_placement(obj)
    f, h, p = process_shape(item)
    item['file'] = f
    item['hash'] = h
    item['placement_'] = p
    return item

def parse_assembly(obj):
    assm = {}
    assm['type'] = get_type(obj)
    assm['name'] = get_name(obj)
    assm['label'] = get_label(obj)
    assm['link'] = get_links(obj)
    return assm

def parse_array(obj):
    arr = {}
    arr['type'] = get_type(obj)
    arr['name'] = get_name(obj)
    arr['label'] = get_label(obj)
    arr['shape'] = get_shape(obj)
    arr['base'] = get_base(obj)
    arr['placement'] = get_placement(obj)
    f, h, p = process_shape(arr)
    arr['file'] = f
    arr['hash'] = h
    arr['placement_'] = p
    return arr

def parse_obj(obj):
    t = get_type(obj)
    if t == "item":
        return parse_item(obj)
    if t == "array":
        return parse_array(obj)
    if t == "assembly":
        return parse_assembly(obj)
    return None

def convert_placement(placement):
    qx, qy, qz, qw, tx, ty, tz = placement
    return [qx,qy,qz,qw,tx/1000.0,ty/1000.0,tz/1000.0]

def sort_by_order(list1, list2):
    order = {v: i for i, v in enumerate(list2)}
    return sorted(list1, key=lambda x: order.get(x, len(order)))

def hash_to_name(h):
    return h[:8]+".brp"

def get_catalog(assm_file):
    with zipfile.ZipFile(assm_file) as z:
        with z.open("Document.xml") as f:
            tree = et.parse(f)
    root = tree.getroot()
    objs = root.find("./ObjectData")

    cata = {}
    for o in objs:
        name = get_name(o)
        parsed = parse_obj(o)
        if parsed is not None:
            cata[name] = parsed
    return cata

def get_hash_to_key(cata):
    hash_to_key = {}

    for key, val in cata.items():
        if 'hash' not in val:
            continue
        h = val['hash']
        if h not in hash_to_key:
            hash_to_key[h] = []
        hash_to_key[h].append(key)
    return hash_to_key

def get_hash_to_smallest_key(hash_to_key):
    hash_to_smallest_key = {}
    for h, keys in hash_to_key.items():
        hash_to_smallest_key[h] = sorted(keys)[0]
    return hash_to_smallest_key

def get_name_from_ext(lookup, ext):
    _, name = lookup.get(f'fcstd://{ext}', ('', ext))
    return name

def get_all_symbols(cata, hash_to_smallest_key):
    assms = []
    items = list(hash_to_smallest_key.values())
    for key, val in cata.items():
        if 'hash' not in val:
            assms.append(key)

    return items+assms+[root_name]

current_catalog = get_current_catalog()
cache_folder = unzip_fcstd(assm_file)
Path(cache_folder, "artifact").mkdir(parents=True, exist_ok=True)
Path(output_folder, "artifact").mkdir(parents=True, exist_ok=True)

hash_to_file = get_hash_to_file(current_catalog)
current_ext_to_qualifier = get_ext_to_qualifier(current_catalog)
current_symbol_order = {}

bpo_files = list(Path(output_folder).rglob("*.bpo"))
for filepath in bpo_files:
    current_symbol_order[str(filepath)] = list(list(zip(*get_symbol_order(filepath)))[1])

current_ext_lookup = get_ext_lookup(bpo_files)
cata = get_catalog(assm_file)
hash_to_key = get_hash_to_key(cata)
hash_to_sym = get_hash_to_smallest_key(hash_to_key)
all_symbols = get_all_symbols(cata, hash_to_sym)

def artifact_block(name, filename):
    return artifact_block_by_file("model", filename)

def artifact_block_by_file(tag, filename):
    return f'''
    artifact "model" {{
        filename = "{filename}"
        source = "file://artifact/{filename}"
        tag = "{tag}"
    }}
'''

def artifact_block_by_digest(tag, filename):
    digest = sha256_from_file(f"{output_folder}/artifact/{filename}")
    return f'''
    artifact "model" {{
        filename = "{filename}"
        source = "digest:{digest}"
        tag = "{tag}"
    }}
'''

def item_to_bpo(item):
    name = get_name_from_ext(current_ext_lookup, item['name'])
    h = item['hash']
    f = hash_to_name(h)
    return f'''\
item "{name}" {{
    ext = "fcstd://{item['name']}"
    label = "{item['label']}"
{artifact_block(item['name'], f)}}}
'''

def arr_to_bpo(arr, name=''):
    name = get_name_from_ext(current_ext_lookup, arr['name'])
    h = arr['hash']
    f = hash_to_name(h)
    base = arr['base']
    baseh = cata[base]['hash']
    basei = hash_to_sym[baseh]
    placement = default_placement
    from_str = f'''from = [
    {{
        name = "{basei}"
        ref = {get_name_from_ext(current_ext_lookup, basei)}
        qty = 1
        placement = {convert_placement(placement)}
    }}
    ]
'''
    return f'''\
item "{name}" {{
    ext = "fcstd://{arr['name']}"
    label = "{arr['label']}"
    type = "array"
{artifact_block(arr['name'], f)}{from_str}}}
'''

def get_from_str(assm):
    froms = []
    for child in assm['link']:
        if child not in cata:
            continue
        h = cata[child].get('hash', '')
        if h:
            sym = hash_to_sym[h]
            placement = list(map(float, cata[child]['placement']))
        else:
            sym = child
            placement = default_placement
        f = f'''
        {{
            name = "{child}"
            ref = {get_name_from_ext(current_ext_lookup, sym)}
            qty = 1
            placement = {convert_placement(placement)}
        }}'''
        froms.append(f)
    return ','.join(froms)

def assm_to_bpo(assm):
    name = get_name_from_ext(current_ext_lookup, assm['name'])
    return f'''\
item "{name}" {{
    ext = "fcstd://{assm['name']}"
    label = "{assm['label']}"

    from = [{get_from_str(assm)}]
}}
'''

def construct_root(cata, root_name):
    parent = {}
    roots = set()
    for key, val in cata.items():
        if val['type'] == 'assembly':
            for child in val['link']:
                parent[child] = key

    def find_root(item):
        if item in parent:
            return find_root(parent[item])
        return item

    for key in cata:
        root = find_root(key)
        if root not in roots:
            roots.add(root)

    root = {
        "type": "assembly",
        "name": root_name,
        "label": root_name,
        "link": sorted(list(roots))
    }
    return root

cata[root_name] = construct_root(cata, root_name)

to_output = {}
name_to_ext = {}
for ext in all_symbols:
    f, n = current_ext_lookup.get(f"fcstd://{ext}", (main_file, ext))
    name_to_ext[n] = ext
    if f not in to_output:
        to_output[f] = []
    to_output[f].append(n)

for path in to_output:
    current_order = current_symbol_order.get(path, [])
    reordered = sort_by_order(to_output[path], current_order)
    with open(path, 'w') as f:
        if path == main_file:
            f.write(f'module "{module_name}" {{}}\n\n')
        blocks = []
        for key in reordered:
            ext = name_to_ext[key]
            val = cata[ext]
            if val['type'] == 'item':
                block = item_to_bpo(val)
                if len(block) > 0:
                    blocks.append(block)
            if val['type'] == 'array':
                block = arr_to_bpo(val)
                if len(block) > 0:
                    blocks.append(block)
            if val['type'] == 'assembly':
                block = assm_to_bpo(val)
                if len(block) > 0:
                    blocks.append(block)
        f.write('\n'.join(blocks))

for key, val in hash_to_file.items():
    try:
        shutil.copy(Path(cache_folder, 'artifact', val), Path(output_folder, 'artifact', hash_to_name(key)))
    except:
        continue
