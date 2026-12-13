"""Offline batched inference for the local live agent. Stdin/stdout are JSON lines."""
import hashlib
import json
from pathlib import Path
import sys

MODELS = {
    "3b": ("mlx-community/Qwen2.5-Coder-3B-Instruct-4bit@3dd939c621c08e5753d5b89f35a2642cd83b98ca",
           "d448aef7ea541ec604ec05f6aef13b80a0017c6cc7acb9261a005e0358995db9"),
    "7b": ("mlx-community/Qwen2.5-Coder-7B-Instruct-4bit@019cc73c45c770444708a6dd8690c66243cc5c80",
           "56a3d94706833f753e6c6b47ea57af8ef638cd8cc1d74eca1142ba640b26060e"),
}


def main(folder, model_size):
    import mlx.core as mx
    from mlx_lm import batch_generate, load
    from mlx_lm.sample_utils import make_sampler

    _, expected = MODELS[model_size]
    with (folder / "model.safetensors").open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != expected:
            raise ValueError("Unexpected model checksum")
    model, tokenizer = load(str(folder))
    mx.set_cache_limit(256 * 1024 * 1024)
    print(json.dumps({"ready": expected}), flush=True)
    for line in sys.stdin:
        request = json.loads(line)
        mx.random.seed(request["seed"])
        tokens = [tokenizer.apply_chat_template([
            {"role": "system", "content": "You are a careful Python developer. Follow the specified output format."},
            {"role": "user", "content": text},
        ], tokenize=True, add_generation_prompt=True) for text in request["prompts"]]
        tokens = [list(getattr(t, "input_ids", t)) for t in tokens]
        response = batch_generate(model, tokenizer, tokens, max_tokens=request["max_tokens"],
                                  sampler=make_sampler(temp=0.2, top_p=0.95), return_token_ids=True)
        print(json.dumps([dict(text=text, input=len(prompt), output=len(ids))
                          for text, prompt, ids in zip(response.texts, tokens, response.token_ids, strict=True)]), flush=True)


if __name__ == "__main__":
    main(Path.cwd(), sys.argv[1] if len(sys.argv) > 1 else "3b")
