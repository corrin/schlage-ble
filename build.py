"""Bundle the integration with its protocol library for a local HA install."""

import zipfile
from pathlib import Path

root = Path(__file__).resolve().parent
out = root / "dist" / "schlage_ble.zip"
out.parent.mkdir(exist_ok=True)
component = root / "custom_components" / "schlage_ble"
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as bundle:
    for path in sorted(component.rglob("*")):
        if path.suffix in (".py", ".json"):
            bundle.writestr(
                path.relative_to(root).as_posix(),
                path.read_bytes().replace(b"from schlage_ble.", b"from .protocol."),
            )
    for path in sorted((root / "schlage_ble").glob("*.py")):
        bundle.write(path, "custom_components/schlage_ble/protocol/" + path.name)
    bundle.write(root / "LICENSE", "custom_components/schlage_ble/LICENSE")
