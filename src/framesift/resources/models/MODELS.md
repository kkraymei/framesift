# Local inference models

All inference runs locally with ONNX Runtime (CPU, or optionally Core ML on macOS for detect.onnx and
pose.onnx) or OpenCV DNN. No photos are uploaded and no
model downloads occur while using the desktop app.

The detection and human pose models use official Ultralytics YOLO11 weights (release v8.3.0), exported locally to
ONNX with Ultralytics 8.4.236, onnx 1.19.1 and onnxslim 0.1.99:
`YOLO(weights).export(format="onnx", imgsz=640, opset=17, simplify=True, dynamic=False, nms=False)`.
Input `images` 1x3x640x640 float; output `output0` 1x84x8400 (detect) or 1x56x8400 (pose).

* COCO detection (detect.onnx): YOLO11s
  https://github.com/ultralytics/assets/releases/download/v8.3.0/yolo11s.pt
  Weights SHA256: `85a76fe86dd8afe384648546b56a7a78580c7cb7b404fc595f97969322d502d5`
  ONNX SHA256: `c2d0a0ea5d1baddb6c290c6a34bf768ae396b20262c8304c3391e2b7f6898333`
* Human keypoints (pose.onnx): YOLO11s-pose
  https://github.com/ultralytics/assets/releases/download/v8.3.0/yolo11s-pose.pt
  Weights SHA256: `1060bda4a27012060eca246f9b2adeea22eabb045a1e58f8d229be29b7ebc2ba`
  ONNX SHA256: `d8eed236b220934d74cf6b1aee67b01635a2587825aa57968885b127ce571dd2`

Upstream model source and training/export implementation:
https://github.com/ultralytics/ultralytics
https://docs.ultralytics.com/tasks/pose/

These YOLO11 models are AGPL-3.0 licensed; the full license is included in
AGPL-3.0.txt. Retain the notices and corresponding source when redistributing;
this project is delivered with its editable Python source, not just an executable.
ONNX Runtime is MIT licensed; its package notices are included with the build.

Dominant-object categories are model estimates. Posture labels are conservative
keypoint heuristics, not a trained general action recognition model. The app does
not recognize identities, expressions, intent, or every animal/vehicle species.

## Face and animal models

* yunet.onnx (YuNet, OpenCV Zoo, MIT, see YUNET-LICENSE.txt)
  https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx
  SHA256 8F2383E4DD3CFBB4553EA8718107FC0423210DC964F9F4280604804ED2552FA4
* mesh.onnx (MediaPipe Face Mesh ONNX conversion, Apache 2.0, see APACHE-2.0.txt)
  https://github.com/yakhyo/mediapipe-face-mesh-onnx/releases/download/weights/face_mesh_Nx3x192x192.onnx
  SHA256 3CA77CF59C18E4DA0ECCB46695BF604683FA564253E3385892981A5C274FB10F
* animal.onnx (ViTPose S / APT-36K, see VITPOSE-LICENSE.txt and upstream model card)
  https://huggingface.co/JunkyByte/easy_ViTPose/resolve/main/onnx/apt36k/vitpose-s-apt36k.onnx
  SHA256 2A40F76421D87F1B03F1204949D67014DBB876B7572C2BBC60CE2BE45F6B4172

## Similar grouping features

* embed.onnx (DINOv2-small, Meta AI, Apache 2.0, see APACHE-2.0.txt)
  https://huggingface.co/facebook/dinov2-small (revision ed25f3a31f01632728cabb09d1542f84ab7b0056)
  Weights model.safetensors SHA256: `ae1e99fcefd534ed978cdeb8326f08030c96e28b7a81ffcbc98a857c84d14be1`
  Exported locally with PyTorch 2.15.0 (CPU) and transformers 5.27.1 via
  `torch.onnx.export(..., opset_version=17, dynamo=False)`, eager attention.
  Input `pixels` 1x3x224x224 (ImageNet mean/std); outputs `cls` and `patch_mean`, both 1x384,
  taken after the final layer norm. ONNX Runtime matches PyTorch within 2e-5.
  ONNX SHA256: `1e2b8f7aff39bfee4aeb22ed50dcafdda04fccb64e4c205911ccfb92d8879bb3`
  Upstream: https://github.com/facebookresearch/dinov2

The feature describes image content for grouping shooting sequences only; it is not used
to recognise people or identities.
