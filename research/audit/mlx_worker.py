"""Offline batched inference for the local live agent. Stdin/stdout are JSON lines."""
import hashlib
import json
from pathlib import Path
import sys

WEIGHTS = "d448aef7ea541ec604ec05f6aef13b80a0017c6cc7acb9261a005e0358995db9"


def main(folder):
    import mlx.core as mx
    from mlx_lm import batch_generate, load
    from mlx_lm.sample_utils import make_sampler

    with (folder / "model.safetensors").open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != WEIGHTS:
            raise ValueError("Unexpected model checksum")
    model, tokenizer = load(str(folder))
    mx.set_cache_limit(256 * 1024 * 1024)
    print(json.dumps({"ready": WEIGHTS}), flush=True)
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
    main(Path(sys.argv[1]))
