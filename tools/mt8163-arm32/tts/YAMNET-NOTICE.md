# YAMNet (sound events)

`usr/local/share/libreecho/sound/yamnet.onnx` is Google's YAMNet AudioSet
sound classifier, as published for MediaPipe
(`mediapipe-models/audio_classifier/yamnet/float32/1/yamnet.tflite`, sha256
`4d8b4a53282dc83ef04e3e7dbc4fbc98082e34e44ed798e16c3a0cdd4c584faf`), converted
to ONNX with tf2onnx 1.17.0 (opset 13), without other changes.

Copyright The TensorFlow Authors. Licensed under the Apache License, Version
2.0; the full license text is in `runtime/sherpa-onnx-Apache-2.0.txt` beside
this file. The model is used by `libreecho-soundd`, which this payload also
carries: sound events share the TTS payload slot so that adding them does not
change the device's signed feature set.
