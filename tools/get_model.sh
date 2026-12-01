#!/usr/bin/env bash
# Build the detection model (YOLOv9 small, 320x320) and put it where the
# config expects it: config/model_cache/yolov9-s-320.onnx
#
# This is the recipe from the Frigate documentation. It downloads the YOLOv9
# code and weights (GPL-3.0, by WongKinYiu) and converts them on your PC.
# Takes 5 to 15 minutes and several GB of temporary disk space.
set -euo pipefail
cd "$(dirname "$0")/.."

SIZE="${1:-s}"
IMG="${2:-320}"
OUT="config/model_cache"
mkdir -p "$OUT"

docker build "$OUT" --build-arg MODEL_SIZE="$SIZE" --build-arg IMG_SIZE="$IMG" --output "$OUT" -f- <<'EOF'
FROM python:3.11 AS build
RUN apt-get update && apt-get install --no-install-recommends -y libgl1 && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.8.0 /uv /bin/
WORKDIR /yolov9
ADD https://github.com/WongKinYiu/yolov9.git .
RUN uv pip install --system -r requirements.txt
RUN uv pip install --system onnx==1.18.0 onnxruntime onnx-simplifier>=0.4.1 onnxscript
ARG MODEL_SIZE
ARG IMG_SIZE
ADD https://github.com/WongKinYiu/yolov9/releases/download/v0.1/yolov9-${MODEL_SIZE}-converted.pt yolov9-${MODEL_SIZE}.pt
RUN sed -i "s/ckpt = torch.load(attempt_download(w), map_location='cpu')/ckpt = torch.load(attempt_download(w), map_location='cpu', weights_only=False)/g" models/experimental.py
RUN python3 export.py --weights ./yolov9-${MODEL_SIZE}.pt --imgsz ${IMG_SIZE} --simplify --include onnx
FROM scratch
ARG MODEL_SIZE
ARG IMG_SIZE
COPY --from=build /yolov9/yolov9-${MODEL_SIZE}.onnx /yolov9-${MODEL_SIZE}-${IMG_SIZE}.onnx
EOF

echo "Done: $OUT/yolov9-$SIZE-$IMG.onnx"
