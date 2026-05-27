#!/usr/bin/env python3
"""c2pa-video-sign — Local C2PA signer for AI-generated video.

Usage:
    c2pa-video-sign init [--author NAME] [--org ORG]
    c2pa-video-sign sign <input> -m <model> [-t <target>] [-o <output>]
    c2pa-video-sign verify <input>
    c2pa-video-sign info
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import c2pa
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.x509.oid import NameOID

__version__ = "0.1.0"

# ----------------------------------------------------------------------------
# Config locations
# ----------------------------------------------------------------------------
CONFIG_DIR = Path(
    os.environ.get("C2PA_VIDEO_SIGN_HOME")
    or (Path.home() / ".config" / "c2pa-video-sign")
)
CERT_PATH = CONFIG_DIR / "chain.pem"
KEY_PATH = CONFIG_DIR / "signer.pk8.key"
CONFIG_FILE = CONFIG_DIR / "config.json"

# ----------------------------------------------------------------------------
# Presets
# ----------------------------------------------------------------------------
MODEL_PRESETS = {
    "veo":      {"name": "Veo",            "version": "2",   "publisher": "Google"},
    "veo3":     {"name": "Veo 3",          "version": "3",   "publisher": "Google"},
    "sora":     {"name": "Sora",           "version": "1.0", "publisher": "OpenAI"},
    "seedance": {"name": "Seedance",       "version": "2.0", "publisher": "ByteDance"},
    "runway":   {"name": "Runway Gen-3",   "version": "3",   "publisher": "Runway"},
    "kling":    {"name": "Kling",          "version": "1.5", "publisher": "Kuaishou"},
    "pika":     {"name": "Pika",           "version": "1.5", "publisher": "Pika Labs"},
    "luma":     {"name": "Dream Machine",  "version": "1.6", "publisher": "Luma AI"},
    "hailuo":   {"name": "Hailuo",         "version": "1.0", "publisher": "MiniMax"},
    "wan":      {"name": "Wan",            "version": "2.1", "publisher": "Alibaba"},
}

# ffmpeg argument presets per platform — preserves duration / fps / resolution.
# Only quality, container hints, color tagging, and audio normalization.
TARGET_PRESETS = {
    "x": dict(
        vcodec=[
            "-c:v", "libx264", "-profile:v", "high", "-level", "4.0",
            "-preset", "slow", "-crf", "20", "-pix_fmt", "yuv420p",
            "-g", "48", "-keyint_min", "48", "-sc_threshold", "0",
            "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
        ],
        acodec=["-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2"],
        extra=["-movflags", "+faststart"],
    ),
    "youtube": dict(
        vcodec=[
            "-c:v", "libx264", "-profile:v", "high", "-level", "4.2",
            "-preset", "slow", "-crf", "18", "-pix_fmt", "yuv420p",
            "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
        ],
        acodec=["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"],
        extra=["-movflags", "+faststart"],
    ),
    "instagram": dict(
        vcodec=[
            "-c:v", "libx264", "-profile:v", "high", "-level", "4.0",
            "-preset", "slow", "-crf", "21", "-pix_fmt", "yuv420p",
        ],
        acodec=["-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2"],
        extra=["-movflags", "+faststart"],
    ),
    "tiktok": dict(
        vcodec=[
            "-c:v", "libx264", "-profile:v", "high", "-level", "4.0",
            "-preset", "slow", "-crf", "21", "-pix_fmt", "yuv420p",
        ],
        acodec=["-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2"],
        extra=["-movflags", "+faststart"],
    ),
}


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------
def die(msg: str, code: int = 1) -> None:
    print(f"c2pa-video-sign: error: {msg}", file=sys.stderr)
    sys.exit(code)


def ensure_ffmpeg() -> None:
    if not shutil.which("ffmpeg"):
        die("ffmpeg not found in PATH. Install: https://ffmpeg.org/")


def get_author() -> str:
    if CONFIG_FILE.exists():
        return json.loads(CONFIG_FILE.read_text()).get("author", "anonymous")
    return os.environ.get("USER") or "anonymous"


# ----------------------------------------------------------------------------
# init: self-signed cert chain (CA + leaf), ES256
# ----------------------------------------------------------------------------
def _build_ca(author: str, org: str):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, f"{author} Self-Signed C2PA CA"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, org),
    ])
    now = datetime.now(timezone.utc)
    ski = x509.SubjectKeyIdentifier.from_public_key(key.public_key())
    cert = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now).not_valid_after(now + timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=False, key_cert_sign=True, crl_sign=True,
                content_commitment=False, key_encipherment=False, data_encipherment=False,
                key_agreement=False, encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(ski, critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    return key, cert, name


def _build_leaf(author: str, org: str, ca_key, ca_name):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, f"{author} C2PA Signer"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, org),
    ])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(ca_name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now).not_valid_after(now + timedelta(days=365))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, key_cert_sign=False, crl_sign=False,
                content_commitment=False, key_encipherment=False, data_encipherment=False,
                key_agreement=False, encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        # emailProtection EKU — required by c2pa-rs for ES256
        .add_extension(
            x509.ExtendedKeyUsage([x509.ObjectIdentifier("1.3.6.1.5.5.7.3.4")]),
            critical=True,
        )
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(key.public_key()),
            critical=False,
        )
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    return key, cert


def cmd_init(args) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if KEY_PATH.exists() and not args.force:
        die(f"key already exists at {KEY_PATH} — use --force to overwrite")

    author = args.author or os.environ.get("USER") or "anonymous"
    org = args.org or author

    ca_key, ca_cert, ca_name = _build_ca(author, org)
    leaf_key, leaf_cert = _build_leaf(author, org, ca_key, ca_name)

    # PKCS#8 PEM (c2pa-rs requires it)
    KEY_PATH.write_bytes(leaf_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ))
    try:
        KEY_PATH.chmod(0o600)
    except OSError:
        pass  # Windows

    chain_pem = (
        leaf_cert.public_bytes(serialization.Encoding.PEM)
        + ca_cert.public_bytes(serialization.Encoding.PEM)
    )
    CERT_PATH.write_bytes(chain_pem)
    CONFIG_FILE.write_text(json.dumps({"author": author, "org": org}, indent=2))

    print(f"✓ Generated keys at {CONFIG_DIR}")
    print(f"  Author:        {author}")
    print(f"  Org:           {org}")
    print(f"  Leaf expires:  {leaf_cert.not_valid_after_utc:%Y-%m-%d}")
    print(f"  CA expires:    {ca_cert.not_valid_after_utc:%Y-%m-%d}")


# ----------------------------------------------------------------------------
# sign
# ----------------------------------------------------------------------------
def _load_signer():
    if not (KEY_PATH.exists() and CERT_PATH.exists()):
        die("no keys configured. Run: c2pa-video-sign init")
    priv = serialization.load_pem_private_key(KEY_PATH.read_bytes(), password=None)
    chain_pem_str = CERT_PATH.read_text()

    def sign_cb(data: bytes) -> bytes:
        der_sig = priv.sign(data, ec.ECDSA(hashes.SHA256()))
        r, s = decode_dss_signature(der_sig)
        return r.to_bytes(32, "big") + s.to_bytes(32, "big")

    return c2pa.Signer.from_callback(
        callback=sign_cb,
        alg=c2pa.C2paSigningAlg.ES256,
        certs=chain_pem_str,
        tsa_url=None,
    )


def _build_manifest(model_key: str, author: str, transcoded: bool) -> dict:
    m = MODEL_PRESETS.get(model_key, {
        "name": model_key, "version": "unknown", "publisher": "unknown",
    })
    actions = [{
        "action": "c2pa.created",
        "softwareAgent": {"name": m["name"], "version": m["version"]},
        "digitalSourceType":
            "http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia",
        "description": f"Video generated by {m['name']} from {m['publisher']}.",
    }]
    if transcoded:
        actions.append({
            "action": "c2pa.transcoded",
            "softwareAgent": {"name": "ffmpeg", "version": "libx264/aac"},
            "description":
                "Transcoded for distribution. No semantic content changes.",
        })
    return {
        "claim_generator_info": [{"name": "c2pa-video-sign", "version": __version__}],
        "title": f"Generated with {m['name']}",
        "assertions": [
            {"label": "c2pa.actions.v2", "data": {"actions": actions}},
            {
                "label": "stds.schema-org.CreativeWork",
                "data": {
                    "@context": "https://schema.org",
                    "@type": "CreativeWork",
                    "author": [{"@type": "Person", "name": author}],
                    "creator": [{
                        "@type": "SoftwareApplication",
                        "name": m["name"],
                        "applicationCategory": "Generative AI Video Model",
                        "publisher": {"@type": "Organization", "name": m["publisher"]},
                    }],
                },
            },
        ],
    }


def _reencode(src: Path, dst: Path, target: str) -> None:
    ensure_ffmpeg()
    p = TARGET_PRESETS[target]
    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-i", str(src)]
    cmd += p["vcodec"] + p["acodec"] + p["extra"]
    cmd += [str(dst)]
    subprocess.run(cmd, check=True)


def cmd_sign(args) -> None:
    src = Path(args.input)
    if not src.exists():
        die(f"input not found: {src}")

    author = args.author or get_author()
    signer = _load_signer()

    if args.output:
        dst = Path(args.output)
    else:
        tag = f".{args.target}" if args.target else ".signed"
        dst = src.with_name(f"{src.stem}{tag}{src.suffix}")

    transcoded = False
    with tempfile.TemporaryDirectory() as td:
        if args.target:
            tmp = Path(td) / "transcoded.mp4"
            print(f"→ Re-encoding for {args.target}...")
            _reencode(src, tmp, args.target)
            sign_src = tmp
            transcoded = True
        else:
            sign_src = src

        manifest = _build_manifest(args.model, author, transcoded)
        print(f"→ Signing as {MODEL_PRESETS.get(args.model, {}).get('name', args.model)}...")
        builder = c2pa.Builder(manifest)
        with open(sign_src, "rb") as fi, open(dst, "wb") as fo:
            builder.sign(signer, "video/mp4", fi, fo)

    size_mb = dst.stat().st_size / 1024 / 1024
    print(f"✓ Signed → {dst}  ({size_mb:.2f} MB)")


# ----------------------------------------------------------------------------
# verify
# ----------------------------------------------------------------------------
def cmd_verify(args) -> None:
    src = Path(args.input)
    if not src.exists():
        die(f"input not found: {src}")
    try:
        with open(src, "rb") as f:
            reader = c2pa.Reader("video/mp4", f)
            data = json.loads(reader.json())
        with open(src, "rb") as f:
            state = c2pa.Reader("video/mp4", f).get_validation_state()
    except Exception as e:
        die(f"no C2PA manifest or invalid: {e}")

    am = data.get("active_manifest")
    m = data["manifests"][am]
    sig = m.get("signature_info", {})

    print(f"File:        {src}")
    print(f"Validation:  {state}")
    print(f"Title:       {m.get('title', '(none)')}")
    print(f"Signed by:   {sig.get('issuer', '?')}")
    print(f"Algorithm:   {sig.get('alg', '?')}")
    print(f"Manifest ID: {am}")
    print()
    print("Actions:")
    for a in m["assertions"]:
        if a["label"].startswith("c2pa.actions"):
            for act in a["data"]["actions"]:
                sw = act.get("softwareAgent", {})
                sw_name = sw.get("name") if isinstance(sw, dict) else sw
                print(f"  - {act['action']:20s} by {sw_name}")


# ----------------------------------------------------------------------------
# info
# ----------------------------------------------------------------------------
def cmd_info(args) -> None:
    print(f"c2pa-video-sign v{__version__}")
    print(f"Config dir:  {CONFIG_DIR}")
    print(f"Cert:        {'✓ ' + str(CERT_PATH) if CERT_PATH.exists() else '✗ (run: c2pa-video-sign init)'}")
    print(f"Key:         {'✓ ' + str(KEY_PATH) if KEY_PATH.exists() else '✗'}")
    if CONFIG_FILE.exists():
        cfg = json.loads(CONFIG_FILE.read_text())
        print(f"Author:      {cfg.get('author')}")
        print(f"Org:         {cfg.get('org')}")
    if CERT_PATH.exists():
        cert = x509.load_pem_x509_certificate(CERT_PATH.read_bytes())
        print(f"Leaf expires: {cert.not_valid_after_utc:%Y-%m-%d}")
    print()
    print(f"Models:   {', '.join(MODEL_PRESETS.keys())}")
    print(f"Targets:  {', '.join(TARGET_PRESETS.keys())}")


# ----------------------------------------------------------------------------
# Entry point
# ----------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(
        prog="c2pa-video-sign",
        description="Local C2PA signer for AI-generated videos.",
    )
    p.add_argument("--version", action="version", version=f"c2pa-video-sign {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("init", help="Generate self-signed cert + key")
    pi.add_argument("--author", help="Author / common name")
    pi.add_argument("--org", help="Organization")
    pi.add_argument("--force", action="store_true", help="Overwrite existing key")
    pi.set_defaults(func=cmd_init)

    ps = sub.add_parser("sign", help="Sign an MP4 with C2PA manifest")
    ps.add_argument("input", help="Input .mp4 file")
    ps.add_argument("-m", "--model", required=True,
                    help=f"Model used. Built-in: {', '.join(MODEL_PRESETS)}")
    ps.add_argument("-t", "--target",
                    choices=list(TARGET_PRESETS.keys()),
                    help="Optionally re-encode for platform")
    ps.add_argument("-o", "--output", help="Output path (default: <input>.signed.mp4)")
    ps.add_argument("--author", help="Override author name in manifest")
    ps.set_defaults(func=cmd_sign)

    pv = sub.add_parser("verify", help="Verify a signed MP4")
    pv.add_argument("input")
    pv.set_defaults(func=cmd_verify)

    pn = sub.add_parser("info", help="Show config and presets")
    pn.set_defaults(func=cmd_info)

    args = p.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
e-encode for platform")
    ps.add_argument("-o", "--output", help="Output path (default: <input>.signed.mp4)")
    ps.add_argument("--author", help="Override author name in manifest")
    ps.set_defaults(func=cmd_sign)

    pv = sub.add_parser("verify", help="Verify a signed MP4")
    pv.add_argument("input")
    pv.set_defaults(func=cmd_verify)

    pn = sub.add_parser("info", help="Show config and presets")
    pn.set_defaults(func=cmd_info)

    args = p.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
