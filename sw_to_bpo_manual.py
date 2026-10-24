import math
import shutil
import hashlib

from pathlib import Path

tree = {}
ref_lookup = {}
tree_inverse = {}
ref_set = set()
placement_lookup = {}

MODULE_NAME = "github.com/tychonis/urfork"
ROOT_NAME = "10.008"

IMPORT_FOLDER = "/Users/hw/workspace/tychonis/ultirobotics/swexport/test/"
OUTPUT_FOLDER = "/Users/hw/workspace/tychonis/ur_fork"

with open(Path(IMPORT_FOLDER, 'sw-export.csv')) as f:
    for line in f:
        items = line.split(',')
        parent = items[0]
        child = items[1]
        ref = items[2]
        ref_set.add(ref)
        if parent not in tree:
            tree[parent] = []
        tree[parent].append(child)
        tree_inverse[child] = parent
        ref_lookup[child] = ref
        placement_lookup[child] = [float(n) for n in items[3:] if n.strip()]

def sha256_file(path):
    hasher = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()

def hash_filename(digest, ext):
    return f"{digest[:8]}.{ext}"

def clean_name(dirty):
    return "_"+dirty.replace(" ", "_").replace("-", "_").replace(".", "_").replace("×", "x").replace("，", "_").replace("^", "_")

def transform(m):
    """
    Convert SolidWorks MathTransform.ArrayData to quaternion + translation.

    Input m:
      m[0:9]   = rotation matrix
      m[9:12]  = translation
      m[12]    = scale, usually 1
      m[13:16] = unused/reserved

    Returns:
      quat = (x, y, z, w)
      trans = (tx, ty, tz)
    """

    if len(m) < 12:
        raise ValueError(f"Expected at least 12 numbers, got {len(m)}")

    r00, r01, r02 = m[0], m[1], m[2]
    r10, r11, r12 = m[3], m[4], m[5]
    r20, r21, r22 = m[6], m[7], m[8]

    trace = r00 + r11 + r22

    if trace > 0:
        s = math.sqrt(trace + 1.0) * 2.0
        w = 0.25 * s
        x = (r21 - r12) / s
        y = (r02 - r20) / s
        z = (r10 - r01) / s
    elif r00 > r11 and r00 > r22:
        s = math.sqrt(1.0 + r00 - r11 - r22) * 2.0
        w = (r21 - r12) / s
        x = 0.25 * s
        y = (r01 + r10) / s
        z = (r02 + r20) / s
    elif r11 > r22:
        s = math.sqrt(1.0 + r11 - r00 - r22) * 2.0
        w = (r02 - r20) / s
        x = (r01 + r10) / s
        y = 0.25 * s
        z = (r12 + r21) / s
    else:
        s = math.sqrt(1.0 + r22 - r00 - r11) * 2.0
        w = (r10 - r01) / s
        x = (r02 + r20) / s
        y = (r12 + r21) / s
        z = 0.25 * s

    # Normalize, just in case of tiny numerical drift.
    norm = math.sqrt(x*x + y*y + z*z + w*w)
    # Inverse of a unit quaternion is its conjugate.
    quat = (-x / norm, -y / norm, -z / norm, w / norm)

    factor = 1
    trans = (m[9]*factor, m[10]*factor, m[11]*factor)

    return [q for q in quat] + list(trans)

def model_block(name):
    filename = name
    path = Path(IMPORT_FOLDER, "step", f"{filename}.step")
    b = ''
    if Path(path).is_file():
        h = sha256_file(path)
        output_filename = hash_filename(h, "step")
        shutil.copy(path, Path(OUTPUT_FOLDER, "artifact", output_filename))
        b = f'''
    artifact "model" {{
        filename = "{output_filename}"
        source = "{'file://artifact/'+output_filename}"
        tag = "model"
    }}
'''
    return b

def source_block(name):
    filename = name
    path = Path(IMPORT_FOLDER, "src", filename)
    b = ''
    if Path(path).is_file():
        h = sha256_file(path)
        ext = str(path).split(".")[-1]
        output_filename = hash_filename(h, ext)
        shutil.copy(path, Path(OUTPUT_FOLDER, "artifact", output_filename))
        b = f'''
    artifact "source" {{
        filename = "{output_filename}"
        source = "{'file://artifact/'+output_filename}"
        tag = "source"
    }}
'''
    return b

exported = set()

def get_from_str(name):
    froms = []
    for child in tree[name]:
        if not ref_lookup[child] or not placement_lookup[child]:
            continue
        f = f'''
        {{
            name = "{clean_name(child).split("/")[-1]}"
            ref = {clean_name(ref_lookup[child])}
            qty = 1
            placement = {transform(placement_lookup[child])}
        }}'''
        froms.append(f)
    return ','.join(froms)

def leaf_item(name):
    if name not in ref_lookup:
        return ('', '')
    src_name = ref_lookup[name]
    item = clean_name(src_name)
    return (item, f'''
item "{item}" {{
    ext = "sw://{src_name}"
    label = "{src_name}"
{source_block(src_name)}{model_block(src_name)}}}
''')

def non_leaf_item(name):
    if name not in ref_lookup:
        return ('', '')
    src_name = ref_lookup[name]
    item = clean_name(src_name)
    from_str = get_from_str(name)
    if not from_str:
        return leaf_item(name)
    return (item, f'''
item "{item}" {{
    ext = "sw://{src_name}"
    label = "{src_name}"
{source_block(src_name)}{model_block(src_name)}
    from = [{from_str}]
}}
''')

exported = set()
output_file = Path(OUTPUT_FOLDER, f"{ROOT_NAME}.bpo")
with open(output_file, "w") as f:
    f.write(f'module "{MODULE_NAME}" {{}}\n')
    for node in tree:
        item, body = non_leaf_item(node)
        if item not in exported:
            f.write(body)
            exported.add(item)
    for leaf in set(tree_inverse.keys()) - set(tree.keys()):
        item, body = leaf_item(leaf)
        if not item:
            continue
        if item not in exported:
            f.write(body)
            exported.add(item)
