from ..utils import sha256_from_file

def artifact_block_by_file(tag, filename):
    return f'''
    artifact "model" {{
        filename = "{filename}"
        source = "file://artifact/{filename}"
        tag = "{tag}"
    }}
'''

def artifact_block_by_digest(tag, filename):
    digest = sha256_from_file(filename)
    return f'''
    artifact "model" {{
        filename = "{filename}"
        source = "digest:{digest}"
        tag = "{tag}"
    }}
'''
