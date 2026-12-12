Development test kit (not needed to use ClipForge).

`make_test_media.py` builds a synthetic podcast video (speech, laughter bursts, a moving face, scene cuts) plus ground truth.
`fake_transcribe.py` force-aligns its script with pocketsphinx to stand in for Whisper offline.
Extra packages: pip install espeakng-loader pocketsphinx scikit-image
