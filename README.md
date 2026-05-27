# c2pa-video-sign

ローカル完結の **C2PA** 署名 CLI。AI 生成動画に「これは AI 製です」というマニフェストを
ES256 で署名・埋め込みします。**秘密鍵は手元から一切出ません。**

```
$ c2pa-video-sign sign clip.mp4 -m seedance -t x
→ Re-encoding for x...
→ Signing as Seedance...
✓ Signed → clip.x.mp4  (5.46 MB)
```

---

## なぜ作ったか

AI 生成動画はメタ情報を消しても **規格・統計的特徴・SynthID 等で検出される**
時代になりました。今後の正攻法は「正しく自己申告」する側に回ること。
C2PA（Content Credentials）は Adobe / Microsoft / OpenAI / BBC / Sony / Leica
が採択した出自証明の業界標準で、

> 「誰が・いつ・何のモデルで・どんな加工をしたか」

を改ざん検知可能な署名つきでファイルに埋め込みます。
**SaaS に鍵を預けるのは設計上アウト**（鍵漏洩＝過去の全署名の信頼が失墜）
なので、このツールは完全ローカル動作です。

---

## 必要環境

- Python 3.10+
- ffmpeg（PATH に通っていること）
- 対応 OS: macOS / Linux / Windows

---

## インストール

```bash
cd c2pa-video-sign

# uv 推奨（最速）
uv tool install .

# pipx
pipx install .

# pip --user
pip install --user .
```

PATH を通したくない場合はそのまま `python aisign.py ...` でも動きます。

---

## クイックスタート

```bash
# 1. 初回のみ：自己署名 CA + リーフ証明書を生成（~/.config/c2pa-video-sign/）
c2pa-video-sign init --author "firemio" --org "firemio"

# 2. 動画に署名（Seedance 由来 + X 向け再エンコード）
c2pa-video-sign sign video.mp4 -m seedance -t x

# 3. 検証
c2pa-video-sign verify video.x.mp4
```

---

## コマンドリファレンス

### `c2pa-video-sign init`

自己署名 CA とリーフ証明書を生成して `~/.config/c2pa-video-sign/` に保存。

| オプション | 説明 | デフォルト |
|---|---|---|
| `--author <name>` | 証明書 CN ＝ マニフェストの author | `$USER` |
| `--org <name>` | Organization | author と同じ |
| `--force` | 既存鍵を上書き | off |

生成物：
- `chain.pem` — リーフ証明書 + CA 証明書
- `signer.pk8.key` — リーフ秘密鍵（PKCS#8 ES256、mode 600）
- `config.json` — author / org

CA は 10 年、リーフは 1 年で失効。期限が近づいたら `init --force` で再発行。

---

### `c2pa-video-sign sign <input> -m <model> [-t <target>] [-o <out>]`

| オプション | 説明 |
|---|---|
| `-m, --model` | **必須**。生成モデル名（プリセットor任意文字列）|
| `-t, --target` | 配信先プリセットで再エンコード（省略時は署名のみ）|
| `-o, --output` | 出力パス（省略時は `<input>.<target or signed>.mp4`）|
| `--author` | このファイル限定で author 上書き |

**動画は再エンコードしても長さ・FPS・解像度は変えません。** 検出回避目的の
シグナル偽装は意図的に実装していません。

#### モデルプリセット

| キー | モデル | バージョン | 提供元 |
|---|---|---|---|
| `veo` | Veo | 2 | Google |
| `veo3` | Veo 3 | 3 | Google |
| `sora` | Sora | 1.0 | OpenAI |
| `seedance` | Seedance | 2.0 | ByteDance |
| `runway` | Runway Gen-3 | 3 | Runway |
| `kling` | Kling | 1.5 | Kuaishou |
| `pika` | Pika | 1.5 | Pika Labs |
| `luma` | Dream Machine | 1.6 | Luma AI |
| `hailuo` | Hailuo | 1.0 | MiniMax |
| `wan` | Wan | 2.1 | Alibaba |

任意の文字列も渡せます（`-m "MyCustomModel"`）。

#### 配信先プリセット（ffmpeg）

| キー | 用途 | 主要パラメータ |
|---|---|---|
| `x` | X (Twitter) | H.264 High@L4.0 / CRF20 / AAC 128k / faststart / GOP48 |
| `youtube` | YouTube | H.264 High@L4.2 / CRF18 / AAC 192k 48kHz / faststart |
| `instagram` | Instagram | H.264 High@L4.0 / CRF21 / AAC 128k / faststart |
| `tiktok` | TikTok | 同上 |

---

### `c2pa-video-sign verify <input>`

埋め込まれた C2PA マニフェストを検証して内容を表示。

```
File:        video.x.mp4
Validation:  Valid
Title:       Generated with Seedance
Signed by:   firemio
Algorithm:   Es256
Manifest ID: urn:c2pa:2a63d4df-...

Actions:
  - c2pa.created         by Seedance
  - c2pa.transcoded      by ffmpeg
```

---

### `c2pa-video-sign info`

現在の設定・証明書状態・利用可能なプリセット一覧を表示。

---

## 使用例

```bash
# Veo 製動画を署名のみ
c2pa-video-sign sign output.mp4 -m veo

# Sora 製を YouTube 向けに高画質再エンコード
c2pa-video-sign sign clip.mp4 -m sora -t youtube -o clip_yt.mp4

# プリセットにないモデルを明示
c2pa-video-sign sign exp.mp4 -m "experimental-vid-model-v0.3"

# 別アカウントで署名（複数ペルソナ運用）
C2PA_VIDEO_SIGN_HOME=~/.config/c2pa-video-sign_alt c2pa-video-sign init --author "another"
C2PA_VIDEO_SIGN_HOME=~/.config/c2pa-video-sign_alt c2pa-video-sign sign clip.mp4 -m seedance
```

---

## 設計と内部

### アーキテクチャ

```
入力動画
   │
   ├─ (-t 指定時) ffmpeg 再エンコード ──┐
   │                                     │
   ├─ マニフェスト構築                   │
   │   ├─ c2pa.actions.v2                │
   │   │   ├─ c2pa.created (model)       │
   │   │   └─ c2pa.transcoded (if any)   │
   │   └─ stds.schema-org.CreativeWork   │
   │                                     │
   └─ ES256 署名 (callback signer) ──────┤
       ↓                                 │
       SubjectKeyIdentifier              │
       AuthorityKeyIdentifier            │
       EKU=emailProtection               │
                                         ↓
                                  出力 MP4 (C2PA jumbf box 埋込)
```

### 依存ライブラリ

- [`c2pa-python`](https://pypi.org/project/c2pa-python/) — C2PA SDK（Rust 実装の Python バインディング）
- [`cryptography`](https://pypi.org/project/cryptography/) — 証明書 / 鍵 / 署名
- `ffmpeg` — 外部 CLI として呼び出し

### 鍵管理

| 項目 | 値 |
|---|---|
| アルゴリズム | ES256（P-256 ECDSA + SHA-256）|
| 形式 | PKCS#8 PEM |
| 配置 | `$C2PA_VIDEO_SIGN_HOME/signer.pk8.key` (デフォルト `~/.config/c2pa-video-sign/`) |
| パーミッション | 600（POSIX 環境のみ）|
| TSA（タイムスタンプ局）| 未使用 |

**バックアップ推奨**：1Password / Bitwarden 等の secure note に
`chain.pem` + `signer.pk8.key` を保管。

---

## 制限と注意

### 自己署名であること

Adobe Content Credentials Verify などの公的検証器では
**「Issuer not in trust list」警告** が出ます。マニフェストの中身（モデル名・
作者・アクション履歴）は正しく読めるので、出自表明としては十分機能します。

正規 CA で発行したい場合：
- [DigiCert C2PA Document Signing](https://www.digicert.com/c2pa)
- [GlobalSign C2PA](https://www.globalsign.com/)

### X / SNS 側の対応状況（2026年5月時点）

- ✅ Adobe / Microsoft / Meta が C2PA バッジ表示対応
- 🟡 LinkedIn / Behance も部分対応
- ❌ X は未表明（ファイル内マニフェストは残るが UI 表示なし）

ファイル単独で検証されればどこでも有効。

### 検出回避はしない

本ツールは**長さ・FPS・解像度・コーデック署名の偽装は意図的に実装していません**。
「実機カメラっぽく見せる加工」をしたい場合の用途には使えません（し、しないでください）。

---

## トラブルシュート

| 症状 | 対処 |
|---|---|
| `ffmpeg not found in PATH` | ffmpeg を入れて PATH に追加 |
| `no keys configured` | `c2pa-video-sign init` を先に実行 |
| `the certificate is invalid` | `c2pa-video-sign init --force` で再生成 |
| Verify で `Invalid` | 動画が C2PA 埋込後に再編集された可能性 |
| 大きな動画でメモリエラー | c2pa-python 側の制限。チャンク化は今後対応予定 |

---

## ロードマップ

- [ ] フォルダ監視（投げ込み→自動署名）
- [ ] OS ネイティブ右クリック統合（macOS Service / Windows shell ext）
- [ ] 複数モデル混在動画用の `ingredient` 機能
- [ ] OS キーチェーン統合（keyring）
- [ ] 画像（JPEG/PNG）対応
- [ ] TSA 連携（オフライン後の事後タイムスタンプ）

---

## ライセンス

MIT
