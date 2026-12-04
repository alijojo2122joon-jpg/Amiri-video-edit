# Amiri Cut Desktop

An offline Windows x64 edition of Amiri Cut using Qt and FFmpeg. The timeline follows the Android project's integer-microsecond model, source in/out points and top-to-bottom layer order. Windows projects use the .amiricut extension and reference the original media on disk.

Import footage or drop files into the window. Select the Overlay or Audio track before importing to that layer. Use the ruler to scrub. Select a clip, change its timing, speed, volume, color or transform in the inspector, then choose Apply. Drag a clip to reposition it. Ctrl+K splits, Ctrl+Z undoes, and Space plays or pauses. The first play after an edit renders a lower-resolution preview using the export compositor. File → Project settings changes the canvas and frame rate. Export MP4 writes H.264/AAC.

The desktop edition currently supports layering video, images, audio, and Persian or English titles. The Android motion tracker, roto tools, masks, keyframe animation and mobile project import are not included in this edition.

For development, install PySide6 6.8.3 and put FFmpeg on PATH, then run python desktop/editor.py. For a Windows installer, install NSIS 3 and run python desktop/windows/build.py --cache wheel-cache --out a-new-directory. The bundled distribution includes Python, Qt, FFmpeg, and Vazirmatn. The Windows desktop workflow tests the installed application and publishes an installer artifact.
