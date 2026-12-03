from __future__ import annotations

import argparse
import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Submit a JSON-defined image batch to a local ComfyUI API."
    )
    parser.add_argument("config", type=Path, help="Batch configuration JSON file")
    parser.add_argument(
        "--timeout",
        type=int,
        default=900,
        help="Maximum seconds to wait for each image (default: 900)",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        help="Optional manifest output path; overrides the JSON setting",
    )
    return parser.parse_args()


def load_config(path: Path) -> tuple[Path, dict]:
    resolved = path.expanduser().resolve()
    data = json.loads(resolved.read_text(encoding="utf-8"))
    if not isinstance(data.get("images"), list) or not data["images"]:
        raise ValueError("The JSON must contain a non-empty 'images' array")
    return resolved, data


def join_blocks(*blocks: str) -> str:
    return "\n\n".join(block.strip() for block in blocks if block and block.strip())


def join_negative(*blocks: str) -> str:
    return "，".join(block.strip(" ，,") for block in blocks if block and block.strip())


def request_json(
    base_url: str,
    path: str,
    method: str = "GET",
    payload: dict | None = None,
) -> dict:
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}{path}",
        data=data,
        headers=headers,
        method=method,
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


def safe_name(value: str) -> str:
    cleaned = re.sub(r"[^0-9A-Za-z._-]+", "_", value).strip("._")
    return cleaned or "image"


def compose_prompts(config: dict, image: dict) -> tuple[str, str]:
    defaults = config.get("prompt_defaults", {})
    positive = join_blocks(
        defaults.get("positive_prefix", ""),
        image.get("positive", ""),
        defaults.get("positive_constraints", ""),
        defaults.get("positive_suffix", ""),
    )
    negative = join_negative(
        defaults.get("negative", ""),
        image.get("negative", ""),
    )
    if not positive:
        raise ValueError(f"Image {image.get('id', '<unknown>')} has no positive prompt")
    return positive, negative


def api_graph(
    workflow: dict,
    positive_prompt: str,
    negative_prompt: str,
    seed: int,
    filename_prefix: str,
) -> dict:
    if workflow.get("qwen_image_native") or workflow.get("text_encoder_class") == "TextEncodeQwenImage21":
        return {
            "1": {
                "class_type": workflow.get("unet_loader_class", "UnetLoaderGGUF"),
                "inputs": {"unet_name": workflow["unet"]},
            },
            "2": {
                "class_type": workflow.get("clip_loader_class", "CLIPLoaderGGUF"),
                "inputs": {
                    "clip_name": workflow["clip"],
                    "type": workflow.get("clip_type", "qwen_image"),
                },
            },
            "4": {
                "class_type": workflow.get("text_encoder_class", "TextEncodeQwenImage21"),
                "inputs": {
                    "clip": ["2", 0],
                    "prompt": positive_prompt,
                    "negative_prompt": negative_prompt,
                    "resolution": workflow.get("resolution", 1024),
                    "vae": ["8", 0],
                },
            },
            "6": {
                "class_type": workflow.get(
                    "latent_image_class", "EmptySD3LatentImage"
                ),
                "inputs": {
                    "width": workflow.get("width", 1920),
                    "height": workflow.get("height", 1080),
                    "batch_size": workflow.get("batch_size", 1),
                },
            },
            "5": {
                "class_type": "KSampler",
                "inputs": {
                    "model": ["1", 0],
                    "positive": ["4", 0],
                    "negative": ["4", 1],
                    "latent_image": ["6", 0],
                    "seed": seed,
                    "steps": workflow.get("steps", 30),
                    "cfg": workflow.get("cfg", 1.5),
                    "sampler_name": workflow.get("sampler", "euler"),
                    "scheduler": workflow.get("scheduler", "simple"),
                    "denoise": workflow.get("denoise", 1.0),
                },
            },
            "8": {
                "class_type": "VAELoader",
                "inputs": {"vae_name": workflow["vae"]},
            },
            "9": {
                "class_type": "VAEDecode",
                "inputs": {"samples": ["5", 0], "vae": ["8", 0]},
            },
            "10": {
                "class_type": "SaveImage",
                "inputs": {
                    "images": ["9", 0],
                    "filename_prefix": filename_prefix,
                },
            },
        }

    return {
        "1": {
            "class_type": workflow.get("unet_loader_class", "UnetLoaderGGUF"),
            "inputs": {"unet_name": workflow["unet"]},
        },
        "2": {
            "class_type": workflow.get("clip_loader_class", "CLIPLoaderGGUF"),
            "inputs": {
                "clip_name": workflow["clip"],
                "type": workflow.get("clip_type", "lumina2"),
            },
        },
        "3": {
            "class_type": workflow.get(
                "model_sampling_class", "ModelSamplingAuraFlow"
            ),
            "inputs": {
                "model": ["1", 0],
                "shift": workflow.get("shift", 3.0),
            },
        },
        "4": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": positive_prompt, "clip": ["2", 0]},
        },
        "5": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": negative_prompt, "clip": ["2", 0]},
        },
        "6": {
            "class_type": workflow.get(
                "latent_image_class", "EmptySD3LatentImage"
            ),
            "inputs": {
                "width": workflow.get("width", 1024),
                "height": workflow.get("height", 576),
                "batch_size": workflow.get("batch_size", 1),
            },
        },
        "7": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["3", 0],
                "positive": ["4", 0],
                "negative": ["5", 0],
                "latent_image": ["6", 0],
                "seed": seed,
                "steps": workflow.get("steps", 9),
                "cfg": workflow.get("cfg", 1.0),
                "sampler_name": workflow.get("sampler", "euler"),
                "scheduler": workflow.get("scheduler", "sgm_uniform"),
                "denoise": workflow.get("denoise", 1.0),
            },
        },
        "8": {
            "class_type": "VAELoader",
            "inputs": {"vae_name": workflow["vae"]},
        },
        "9": {
            "class_type": "VAEDecode",
            "inputs": {"samples": ["7", 0], "vae": ["8", 0]},
        },
        "10": {
            "class_type": "SaveImage",
            "inputs": {
                "images": ["9", 0],
                "filename_prefix": filename_prefix,
            },
        },
    }


def wait_for_result(
    base_url: str,
    prompt_id: str,
    timeout_seconds: int,
) -> dict:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        history = request_json(base_url, f"/history/{prompt_id}")
        if prompt_id in history:
            result = history[prompt_id]
            status = result.get("status", {})
            if status.get("completed"):
                return result
            messages = status.get("messages", [])
            if any(message and message[0] == "execution_error" for message in messages):
                raise RuntimeError(json.dumps(messages, ensure_ascii=False))
        time.sleep(2)
    raise TimeoutError(f"Timed out waiting for prompt {prompt_id}")


def output_paths(result: dict, output_root: Path) -> list[str]:
    paths: list[str] = []
    for node_output in result.get("outputs", {}).values():
        for image in node_output.get("images", []):
            path = output_root / image.get("subfolder", "") / image["filename"]
            paths.append(str(path.resolve()))
    return paths


def resolve_manifest_path(
    config_path: Path,
    config: dict,
    cli_manifest: Path | None,
) -> Path:
    candidate = cli_manifest or Path(
        config.get("manifest_path", f"{config_path.stem}_manifest.json")
    )
    if not candidate.is_absolute():
        candidate = config_path.parent / candidate
    return candidate.resolve()


def main() -> None:
    args = parse_args()
    config_path, config = load_config(args.config)
    base_url = config.get("comfy_url", "http://127.0.0.1:8188")
    output_root = Path(config["output_root"]).expanduser().resolve()
    workflow = config["workflow"]
    base_prefix = config.get("filename_prefix", config_path.stem)
    base_seed = int(workflow.get("base_seed", 0))
    client_id = config.get("client_id", f"codex-{config_path.stem}")
    manifest_path = resolve_manifest_path(config_path, config, args.manifest)

    request_json(base_url, "/system_stats")
    generated = []

    for index, image in enumerate(config["images"]):
        image_id = str(image.get("id", f"image-{index + 1}"))
        seed = int(image.get("seed", base_seed + index))
        positive_prompt, negative_prompt = compose_prompts(config, image)
        image_prefix = image.get(
            "filename_prefix",
            f"{base_prefix}/{safe_name(image_id)}",
        )
        graph = api_graph(
            workflow,
            positive_prompt,
            negative_prompt,
            seed,
            image_prefix,
        )

        print(f"QUEUE {image_id} seed={seed}", flush=True)
        response = request_json(
            base_url,
            "/prompt",
            method="POST",
            payload={"prompt": graph, "client_id": client_id},
        )
        prompt_id = response.get("prompt_id")
        if not prompt_id:
            raise RuntimeError(json.dumps(response, ensure_ascii=False))
        if response.get("node_errors"):
            raise RuntimeError(json.dumps(response["node_errors"], ensure_ascii=False))

        result = wait_for_result(base_url, prompt_id, args.timeout)
        paths = output_paths(result, output_root)
        if not paths:
            raise RuntimeError(f"No output images returned for {image_id}")
        generated.append(
            {
                "id": image_id,
                "seed": seed,
                "prompt_id": prompt_id,
                "positive": positive_prompt,
                "negative": negative_prompt,
                "paths": paths,
            }
        )
        print(f"DONE {image_id} {' | '.join(paths)}", flush=True)

    manifest = {
        "generated_at": datetime.now().astimezone().isoformat(),
        "config": str(config_path),
        "comfy_url": base_url,
        "workflow": workflow,
        "generated": generated,
    }
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"MANIFEST {manifest_path}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"ComfyUI HTTP {error.code}: {body}") from error
