"""Build standalone WeeWX extension archives from one source revision."""
import argparse
import ast
from pathlib import Path
import zipfile


STANDARD_MODULES = {
    "rtldavis.py", "rtldavis_receiver.py", "rtldavis_dsp.py",
    "rtldavis_driver_support.py", "rtldavis_variant.py",
}
DIAGNOSTIC_MODULES = STANDARD_MODULES | {
    "rtldavis_gust_diagnostics.py", "rtldavis_frame_diagnostics.py",
    "rtldavis_receiver_diagnostics.py", "rtldavis_diagnostic_storage.py",
    "rtldavis_diagnostic_controller.py", "rtldavis_wind_validation.py",
    "rtldavis_wind_sample_capture.py",
}
VARIANTS = ("legacy", "standard", "diagnostics")


def modules_for(variant):
    if variant not in VARIANTS:
        raise ValueError("Unknown package variant: " + variant)
    return STANDARD_MODULES if variant == "standard" else DIAGNOSTIC_MODULES


def build(variant="legacy"):
    """Build one archive; legacy retains the existing full-package filename."""
    modules = modules_for(variant)
    root = Path(__file__).resolve().parents[1]
    tree = ast.parse((root / 'bin/user/rtldavis.py').read_text(encoding='utf-8'))
    version = next(ast.literal_eval(node.value) for node in tree.body
                   if isinstance(node, ast.Assign)
                   and any(isinstance(target, ast.Name) and target.id == 'DRIVER_VERSION'
                           for target in node.targets))
    installer = (root / 'install.py').read_text()
    if 'version="%s"' % version not in installer:
        raise ValueError('Installer and driver versions differ')
    name = 'weewx-rtldavis-%s' % version
    if variant != "legacy":
        name += "-" + variant
    output = root / 'dist' / (name + '.zip')
    output.parent.mkdir(exist_ok=True)

    # Keep the installer metadata and extension identity; replace only its
    # explicit file manifest with the selected module set.
    manifest = next(node.value for node in ast.walk(ast.parse(installer))
                    if isinstance(node, ast.keyword) and node.arg == "files")
    if {Path(p).name for _, paths in ast.literal_eval(manifest)
            for p in paths} != DIAGNOSTIC_MODULES:
        raise ValueError("Source installer manifest differs from diagnostics modules")
    lines = installer.splitlines(keepends=True)
    start, end = manifest.lineno - 1, manifest.end_lineno - 1
    prefix = lines[start][:manifest.col_offset]
    suffix = lines[end][manifest.end_col_offset:]
    installer = ''.join(lines[:start]) + prefix + repr([
        ('bin/user', ['bin/user/' + module for module in sorted(modules)])
    ]) + suffix + ''.join(lines[end + 1:])

    sources = ['docs', 'README.md', 'CHANGELOG.md', 'changelog', 'license']
    with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name + '/install.py', installer)
        for module in sorted(modules):
            path = root / 'bin/user' / module
            target = name + '/bin/user/' + module
            if module == "rtldavis_variant.py":
                identity = "standard" if variant == "standard" else "diagnostics"
                archive.writestr(target, 'DRIVER_VARIANT = %r\n' % identity)
            else:
                archive.write(path, target)
        for source in sources:
            path = root / source
            for file in sorted(path.rglob('*')) if path.is_dir() else [path]:
                if file.is_file() and '__pycache__' not in file.parts and file.suffix != '.pyc':
                    archive.write(file, str(Path(name) / file.relative_to(root)))
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--variant', choices=(*VARIANTS, 'all'), default='legacy')
    args = parser.parse_args()
    for variant in VARIANTS if args.variant == 'all' else (args.variant,):
        print(build(variant))
