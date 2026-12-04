import pkg_resources
from pathlib import Path
import os

def parse_requirements(file):
    reqs = {}
    for line in Path(file).read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            pkg = pkg_resources.Requirement.parse(line)
            reqs[pkg.name.lower()] = str(pkg)
    return reqs

def compare_requirements():
    # Get current environment
    env_name = os.environ.get("CONDA_DEFAULT_ENV", "unknown")

    # Merge requirements
    req1 = parse_requirements("requirements.txt")
    req2 = parse_requirements(f"requirements_{env_name}.txt")
    merged = {**req1, **req2}

    # Get installed packages
    installed = {dist.key: dist.version for dist in pkg_resources.working_set}

    new = []
    changed = []

    for pkg_name, req_str in merged.items():
        if pkg_name not in installed:
            new.append(req_str)
        else:
            if not pkg_resources.Requirement.parse(req_str).specifier.contains(installed[pkg_name], prereleases=True):
                changed.append((pkg_name, installed[pkg_name], req_str))

    # Write to file
    output_lines = [f"Conda environment: {env_name}", ""]
    output_lines.append("New packages:")
    for pkg in new:
        output_lines.append(f"  {pkg}")

    output_lines.append("\nChanged packages:")
    for name, current, required in changed:
        output_lines.append(f"  {name}: installed {current} -> required {required}")

    Path(f"changes_requirements_{env_name}.txt").write_text("\n".join(output_lines))

if __name__ == "__main__":
    compare_requirements()