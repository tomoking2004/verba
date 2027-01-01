# -*- mode: python ; coding: utf-8 -*-
"""How PyInstaller makes dist/Verba.exe: one file, without a console, that shows a splash screen while it starts.

Run by build.ps1, which has left the version resource (version.txt) and the splash screens (splash/)
in the build's work folder.
"""

import base64
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

SCRIPTS = Path(SPECPATH)
ROOT = SCRIPTS.parent
MADE = Path(workpath).parent  # The work folder given to PyInstaller, whose own files go in a folder inside it


class ScaledSplash(Splash):
    """A splash screen that is as large, and as sharp, at every display scale.

    PyInstaller shows the one image it is given pixel for pixel, whatever the display scale. Here the script
    that shows it also carries the image drawn for each larger scale, and puts up the one for the scale of the PC.
    The window stays hidden until it has the size of its image: it appeared at Tk's own size for a moment otherwise.
    Takes the images of the scales over 100% (percent, path) as `scaled`.
    """

    LOADED = "unset _image_data"  # The line of PyInstaller's script after which the image of 100% is in place

    def __init__(self, image_file, binaries, datas, scaled, **kwargs):
        self.scaled = scaled
        super().__init__(image_file, binaries, datas, **kwargs)

    def generate_script(self):
        script = super().generate_script()
        if self.LOADED not in script:
            raise SystemExit("PyInstaller's splash script has changed: ScaledSplash in verba.spec no longer fits it.")
        images = " ".join(f"{percent} {{{base64.b64encode(Path(path).read_bytes()).decode('ascii')}}}"
                          for percent, path in sorted(self.scaled))
        # 96 pixels an inch is 100%. A scale between two images takes the smaller one. Tk measures the inch from
        # the width of the screen in whole millimetres, which leaves it up to 0.8% under the scale: 2% is allowed for.
        choose = "\n".join((
            "wm withdraw .",
            f"foreach {{_scale_percent _scale_image}} {{{images}}} {{",
            "if {[winfo fpixels . 1i] * 102 >= 96 * $_scale_percent} {set _scaled_image $_scale_image}",
            "}",
            "if {[info exists _scaled_image]} {splash_image configure -data $_scaled_image}",
        ))
        script = script.replace(self.LOADED, f"{self.LOADED}\n{choose}", 1) + "\nupdate idletasks\nwm deiconify .\n"
        Path(self.script_name).write_text(script, encoding="utf-8")  # The copy PyInstaller leaves to be read
        return script


a = Analysis(
    [str(ROOT / "app.py")],
    datas=[(str(ROOT / "ui"), "ui"), *collect_data_files("soundcard")],
)
pyz = PYZ(a.pure)
images = {int(path.stem.split("-")[1]): str(path) for path in (MADE / "splash").glob("splash-*.png")}
splash = ScaledSplash(
    images.pop(100),
    binaries=a.binaries,
    datas=a.datas,
    scaled=list(images.items()),
    always_on_top=False,  # A launch that takes long must not keep it over the other windows.
)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    splash,
    splash.binaries,
    name="Verba",
    console=False,
    upx=True,
    icon=str(ROOT / "ui" / "icon.ico"),
    version=str(MADE / "version.txt"),
    manifest=str(SCRIPTS / "exe.manifest"),
)
