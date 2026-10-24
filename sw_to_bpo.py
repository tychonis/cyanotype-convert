#!/usr/bin/env python3
import argparse
import hashlib
import math
import shutil
import subprocess
from pathlib import Path

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def hash_filename(digest, ext):
    return f"{digest[:8]}.{ext}"

def clean_name(dirty):
    return "_" + dirty.replace(" ", "_").replace("-", "_").replace(".", "_").replace("×", "x").replace("，", "_").replace("^", "_")

def sort_by_order(items, order):
    index = {v: i for i, v in enumerate(order)}
    return sorted(items, key=lambda x: index.get(x, len(index)))

def transform(m):
    if len(m) < 12:
        raise ValueError(f"Expected at least 12 numbers, got {len(m)}")
    r00,r01,r02,r10,r11,r12,r20,r21,r22 = m[:9]
    trace = r00 + r11 + r22
    if trace > 0:
        s = math.sqrt(trace + 1.0) * 2.0
        w,x,y,z = 0.25*s, (r21-r12)/s, (r02-r20)/s, (r10-r01)/s
    elif r00 > r11 and r00 > r22:
        s = math.sqrt(1.0+r00-r11-r22)*2.0
        w,x,y,z = (r21-r12)/s, 0.25*s, (r01+r10)/s, (r02+r20)/s
    elif r11 > r22:
        s = math.sqrt(1.0+r11-r00-r22)*2.0
        w,x,y,z = (r02-r20)/s, (r01+r10)/s, 0.25*s, (r12+r21)/s
    else:
        s = math.sqrt(1.0+r22-r00-r11)*2.0
        w,x,y,z = (r10-r01)/s, (r02+r20)/s, (r12+r21)/s, 0.25*s
    norm = math.sqrt(x*x+y*y+z*z+w*w)
    return [-x/norm, -y/norm, -z/norm, w/norm, m[9], m[10], m[11]]

def qconj(q):
    return [-q[0], -q[1], -q[2], q[3]]

def qmul(a,b):
    ax,ay,az,aw=a; bx,by,bz,bw=b
    return [aw*bx+ax*bw+ay*bz-az*by,
            aw*by-ax*bz+ay*bw+az*bx,
            aw*bz+ax*by-ay*bx+az*bw,
            aw*bw-ax*bx-ay*by-az*bz]

def rotate(q,v):
    return qmul(qmul(q,[*v,0.0]),qconj(q))[:3]

def relative_placement(parent, child):
    if parent is None:
        return child
    inv = qconj(parent[:4])
    q = qmul(inv, child[:4])
    d = [child[i+4]-parent[i+4] for i in range(3)]
    return q + rotate(inv,d)

class Converter:
    def __init__(self, input_folder, output_folder, module, root, cyanotype):
        self.input = Path(input_folder)
        self.output = Path(output_folder)
        self.module = module
        self.root = root
        self.cy = cyanotype
        self.tree = {}
        self.refs = {}
        self.placements = {}
        self.ext_lookup = {}
        self.current_order = []

    def run(self):
        csv = self.input / "sw-export.csv"
        if not csv.is_file():
            raise FileNotFoundError(csv)
        (self.output / "artifact").mkdir(parents=True, exist_ok=True)
        out = self.output / f"{self.root}.bpo"
        self.load_existing(out)
        self.load_export(csv)
        self.write(out)

    def load_existing(self, path):
        if not path.is_file():
            return
        r = subprocess.run([self.cy,"symbol","list",str(path)], check=True, capture_output=True, text=True)
        for line in r.stdout.splitlines():
            parts = line.split(" ", 2)
            if len(parts) != 3:
                continue
            _, name, ext = parts
            self.current_order.append(name)
            self.ext_lookup[ext] = name

    def load_export(self, path):
        with open(path) as f:
            for line in f:
                a = line.rstrip("\n").split(",")
                if len(a) < 3:
                    continue
                parent, child, ref = a[:3]
                self.tree.setdefault(parent, []).append(child)
                self.refs[child] = ref
                p = [float(x) for x in a[3:] if x.strip()]
                if p:
                    self.placements[child] = transform(p)

    def item_name(self, ref):
        return self.ext_lookup.get(f"sw://{ref}", clean_name(ref))

    def artifact(self, name, kind):
        if kind == "model":
            path = self.input / "step" / f"{name}.step"
            tag = "model"
        else:
            path = self.input / "src" / name
            tag = "source"
        if not path.is_file():
            return ""
        digest = sha256_file(path)
        ext = "step" if kind == "model" else path.suffix.lstrip(".")
        filename = hash_filename(digest, ext)
        shutil.copy(path, self.output / "artifact" / filename)
        return f"""\n    artifact "{tag}" {{
        filename = "{filename}"
        source = "file://artifact/{filename}"
        tag = "{tag}"
    }}
"""

    def from_str(self, parent):
        out = []
        pp = self.placements.get(parent)
        for child in self.tree[parent]:
            ref = self.refs.get(child)
            cp = self.placements.get(child)
            if not ref or cp is None:
                continue
            p = relative_placement(pp, cp)
            out.append(f"""\n        {{
            name = "{clean_name(child).split("/")[-1]}"
            ref = {self.item_name(ref)}
            qty = 1
            placement = {p}
        }}""")
        return ",".join(out)

    def item(self, name):
        ref = self.refs.get(name)
        if not ref:
            return "", ""
        item = self.item_name(ref)
        fr = self.from_str(name) if name in self.tree else ""
        body = f"""\nitem "{item}" {{
    ext = "sw://{ref}"
    label = "{ref}"
{self.artifact(ref,"source")}{self.artifact(ref,"model")}"""
        if fr:
            body += f"""\n    from = [{fr}]
"""
        body += "}\n"
        return item, body

    def write(self, path):
        blocks = {}
        for name in list(self.tree) + list(set(self.refs) - set(self.tree)):
            item, body = self.item(name)
            if item and item not in blocks:
                blocks[item] = body
        order = sort_by_order(list(blocks), self.current_order)
        with open(path, "w") as f:
            f.write(f'module "{self.module}" {{}}\n')
            for item in order:
                f.write(blocks[item])

def main():
    p = argparse.ArgumentParser(description="Convert a SolidWorks export folder to BPO.")
    p.add_argument("input", help="folder containing sw-export.csv, step/, and src/")
    p.add_argument("output", help="output folder")
    p.add_argument("--module", default="github.com/tychonis/urfork")
    p.add_argument("--root", default="10.008")
    p.add_argument("--cyanotype", default="cyanotype")
    a = p.parse_args()
    Converter(a.input, a.output, a.module, a.root, a.cyanotype).run()

if __name__ == "__main__":
    main()
