"""Serve the local web UI and call the C data-structure core."""

import base64
import binascii
import collections
import ctypes
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path(__file__).resolve().with_name("05_升级版.c")
PAGE = Path(__file__).resolve().with_name("index.html")
BUILD_DIR = ROOT / "临时" / "任务5"
LIBRARY_PATH = BUILD_DIR / "tree_graph_core_v5.dll"
MAX_NODES = 128
INT_MIN = -(2**31)
INT_MAX = 2**31 - 1
MAX_IMAGE_BYTES = 6 * 1024 * 1024
MAX_REQUEST_BYTES = 10 * 1024 * 1024
INT_POINTER = ctypes.POINTER(ctypes.c_int)
PRIVATE_KEY_FILE = (
    Path(os.environ.get("USERPROFILE") or Path.home())
    / ".shangji6" / "deepseek_api_key.txt"
)
RECOGNITION_WINDOW_SECONDS = 60
RECOGNITION_LIMIT_PER_WINDOW = 10
RECOGNITION_LIMIT_PER_DAY = 300


class VisionServiceError(Exception):
    status = 502


class VisionConfigurationError(VisionServiceError):
    status = 503


class RecognitionError(VisionServiceError):
    status = 422


class QuotaExceededError(VisionServiceError):
    status = 429


_quota_lock = threading.Lock()
_recent_usage = collections.defaultdict(collections.deque)
_daily_usage = {"day": "", "count": 0}


def resolve_api_key():
    """Return the server-side key; visitors never supply their own.

    Deployed instances should set DEEPSEEK_API_KEY in the host environment.
    Local runs may keep it in the private, non-deliverable file instead.
    """
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if key:
        return key
    try:
        content = PRIVATE_KEY_FILE.read_text(encoding="utf-8")
    except OSError:
        return ""
    for line in content.splitlines():
        candidate = line.strip()
        if candidate and not candidate.startswith("#"):
            return candidate
    return ""


def enforce_recognition_quota(client_address):
    """Protect the hosted key from being drained by anonymous visitors."""
    now = time.time()
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    address = client_address or "unknown"
    with _quota_lock:
        if _daily_usage["day"] != day:
            _daily_usage["day"] = day
            _daily_usage["count"] = 0
            _recent_usage.clear()
        if _daily_usage["count"] >= RECOGNITION_LIMIT_PER_DAY:
            raise QuotaExceededError(
                f"今日图片识别次数已达上限（{RECOGNITION_LIMIT_PER_DAY} 次），请明天再试。"
            )
        window = _recent_usage[address]
        while window and now - window[0] > RECOGNITION_WINDOW_SECONDS:
            window.popleft()
        if len(window) >= RECOGNITION_LIMIT_PER_WINDOW:
            raise QuotaExceededError(
                f"识别请求过于频繁，请 {RECOGNITION_WINDOW_SECONDS} 秒后再试。"
            )
        window.append(now)
        _daily_usage["count"] += 1


def compile_core(target):
    """Build the shared library through a temporary ASCII path.

    GCC on Windows cannot write the DLL straight into the Chinese project path,
    so the build output goes to a temp file and is copied into place.
    """
    compiler = os.environ.get("CC", "gcc")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
            prefix="tree_graph_core_", suffix=target.suffix, delete=False) as temp:
        temporary_library = Path(temp.name)
    try:
        subprocess.run(
            [
                compiler,
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-shared",
                "-fPIC",
                str(SOURCE),
                "-o",
                str(temporary_library),
            ],
            check=True,
        )
        shutil.copy2(temporary_library, target)
    finally:
        if temporary_library.exists():
            temporary_library.unlink()


def load_core():
    """Load the C core, compiling it only when no fresher library exists.

    A deployed host can ship a prebuilt library and point TREE_CORE_LIBRARY at
    it, so no compiler is needed at runtime.
    """
    configured = os.environ.get("TREE_CORE_LIBRARY", "").strip()
    library_path = Path(configured) if configured else LIBRARY_PATH
    source_exists = SOURCE.exists()
    needs_build = (
        not library_path.exists()
        or (source_exists
            and library_path.stat().st_mtime < SOURCE.stat().st_mtime)
    )
    if needs_build:
        if not source_exists:
            raise RuntimeError(
                "找不到 C 核心库，也找不到 05_升级版.c；"
                "请用 TREE_CORE_LIBRARY 指定预编译库路径。"
            )
        try:
            compile_core(library_path)
        except (OSError, subprocess.CalledProcessError) as exc:
            if not library_path.exists():
                raise RuntimeError(
                    "无法编译 C 核心：请确认已安装 GCC，"
                    "或用 TREE_CORE_LIBRARY 指定预编译共享库。"
                ) from exc
            print(f"警告：C 核心重新编译失败，改用已有库 {library_path.name}。")

    core = ctypes.CDLL(str(library_path))
    core.tree_build.argtypes = [
        INT_POINTER, ctypes.c_int, INT_POINTER, INT_POINTER, INT_POINTER,
        INT_POINTER
    ]
    core.tree_build.restype = ctypes.c_int
    core.tree_traverse.argtypes = [
        INT_POINTER, INT_POINTER, ctypes.c_int,
        ctypes.c_int, INT_POINTER
    ]
    core.tree_traverse.restype = ctypes.c_int
    core.tree_build_from_structure.argtypes = [
        INT_POINTER, ctypes.c_int, INT_POINTER, INT_POINTER,
        INT_POINTER, INT_POINTER, INT_POINTER
    ]
    core.tree_build_from_structure.restype = ctypes.c_int
    core.graph_traverse.argtypes = [
        ctypes.c_int, INT_POINTER, INT_POINTER, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, INT_POINTER
    ]
    core.graph_traverse.restype = ctypes.c_int
    return core


CORE = load_core()


INTEGER_LABEL = re.compile(r"^[+-]?[0-9]+$")
LETTER_LABEL = re.compile(r"^[A-Za-z]$")


def parse_label(token, field_name="标签"):
    """Return (display label, integer code used by the C core).

    Letters are compared and stored by their character code, so the C core can
    keep its int-based node values while the UI shows the original label.
    """
    if type(token) is int:
        if token < INT_MIN or token > INT_MAX:
            raise ValueError(f"{field_name}超出 32 位整数范围。")
        return str(token), token
    if not isinstance(token, str):
        raise ValueError(f"{field_name}必须是整数或单个英文字母。")

    text = token.strip()
    if INTEGER_LABEL.match(text):
        number = int(text, 10)
        if number < INT_MIN or number > INT_MAX:
            raise ValueError(f"{field_name}“{text}”超出 32 位整数范围。")
        return str(number), number
    if LETTER_LABEL.match(text):
        return text, ord(text)
    raise ValueError(f"{field_name}“{text}”必须是整数或单个英文字母。")


def parse_labels(value, field_name, allow_duplicates=True):
    if not isinstance(value, str):
        raise ValueError(f"{field_name}必须是以逗号或空格分隔的标签。")

    tokens = value.replace(",", " ").split()
    if not tokens:
        raise ValueError(f"请填写{field_name}。")
    if len(tokens) > MAX_NODES:
        raise ValueError(f"{field_name}最多支持 {MAX_NODES} 个标签。")

    labels = []
    codes = []
    for token in tokens:
        label, code = parse_label(token, f"{field_name}中的标签")
        labels.append(label)
        codes.append(code)
    if not allow_duplicates and len(set(labels)) != len(labels):
        raise ValueError(f"{field_name}的标签不能重复。")
    return labels, codes


def int_buffer(numbers, size=MAX_NODES):
    padded = list(numbers) + [0] * (size - len(numbers))
    return (ctypes.c_int * size)(*padded)


def call_tree(payload, client_address=None):
    labels, codes = parse_labels(payload.get("values"), "结点序列")
    count = len(codes)
    values_buffer = int_buffer(codes)
    left = int_buffer([])
    right = int_buffer([])
    parent = int_buffer([])
    sequence_index = int_buffer([])
    status = CORE.tree_build(
        values_buffer, count, left, right, parent, sequence_index
    )
    if status == -2:
        raise ValueError("树形过深，超过当前版本的顺序存储容量。")
    if status != 0:
        raise RuntimeError("C 核心创建二叉树失败。")

    depth_order = int_buffer([])
    breadth_order = int_buffer([])
    depth_count = CORE.tree_traverse(left, right, count, 0, depth_order)
    breadth_count = CORE.tree_traverse(left, right, count, 1, breadth_order)
    if depth_count < 0 or breadth_count < 0:
        raise RuntimeError("C 核心遍历二叉树失败。")

    return {
        "kind": "tree",
        "nodes": [
            {
                "id": index,
                "label": labels[index],
                "value": codes[index],
                "left": left[index],
                "right": right[index],
                "parent": parent[index],
            }
            for index in range(count)
        ],
        "sequence": [
            {"index": sequence_index[index], "label": labels[index]}
            for index in range(count)
        ],
        "dfs": [depth_order[i] for i in range(depth_count)],
        "bfs": [breadth_order[i] for i in range(breadth_count)],
    }


def parse_tree_nodes(raw_nodes, root):
    if type(root) is not int or root != 0:
        raise ValueError("二叉树根结点编号必须为 0。")
    if not isinstance(raw_nodes, list) or not 1 <= len(raw_nodes) <= MAX_NODES:
        raise ValueError(f"识别结果必须包含 1 到 {MAX_NODES} 个结点。")

    count = len(raw_nodes)
    labels = []
    codes = []
    left = []
    right = []
    parent_count = [0] * count

    for index, node in enumerate(raw_nodes):
        if (not isinstance(node, dict) or type(node.get("id")) is not int
                or node["id"] != index):
            raise ValueError("识别结果的结点编号必须从 0 连续排列。")
        raw_label = node.get("label", node.get("value"))
        if raw_label is None:
            raise ValueError(f"结点 {index} 缺少标签。")
        label, code = parse_label(raw_label, f"结点 {index} 的标签")

        children = []
        for side in ("left", "right"):
            child = node.get(side)
            if child is None:
                children.append(-1)
            elif type(child) is int and 0 <= child < count:
                parent_count[child] += 1
                if parent_count[child] > 1:
                    raise ValueError("识别结果不是合法二叉树：结点不能有多个父结点。")
                children.append(child)
            else:
                raise ValueError(f"结点 {index} 的 {side} 必须是有效结点编号或 null。")

        labels.append(label)
        codes.append(code)
        left.append(children[0])
        right.append(children[1])

    if parent_count[0] != 0 or any(parent_count[index] != 1
                                   for index in range(1, count)):
        raise ValueError("识别结果不是以结点 0 为根且包含全部结点的二叉树。")

    visited = {0}
    pending = [0]
    while pending:
        current = pending.pop()
        for child in (left[current], right[current]):
            if child != -1:
                if child in visited:
                    raise ValueError("识别结果含有环或重复连接，不是合法二叉树。")
                visited.add(child)
                pending.append(child)
    if len(visited) != count:
        raise ValueError("识别结果含有从根结点不可达的结点。")

    normalized = [
        {
            "id": index,
            "label": labels[index],
            "value": codes[index],
            "left": left[index] if left[index] != -1 else None,
            "right": right[index] if right[index] != -1 else None,
        }
        for index in range(count)
    ]
    return labels, codes, left, right, normalized


def decode_image_data_url(image):
    if not isinstance(image, str) or len(image) > MAX_IMAGE_BYTES * 4 // 3 + 256:
        raise ValueError("图片数据无效或超过 6 MiB。")

    header, separator, encoded = image.partition(",")
    mime_types = {
        "data:image/jpeg;base64": "image/jpeg",
        "data:image/png;base64": "image/png",
        "data:image/gif;base64": "image/gif",
        "data:image/webp;base64": "image/webp",
    }
    mime_type = mime_types.get(header.lower())
    if not separator or mime_type is None or not encoded:
        raise ValueError("仅支持 JPEG、PNG、GIF 或 WebP 图片。")

    try:
        image_bytes = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("图片的 Base64 数据无效。") from exc
    if not image_bytes or len(image_bytes) > MAX_IMAGE_BYTES:
        raise ValueError("图片为空或超过 6 MiB。")

    signatures = {
        "image/jpeg": image_bytes.startswith(b"\xff\xd8\xff"),
        "image/png": image_bytes.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/gif": image_bytes.startswith((b"GIF87a", b"GIF89a")),
        "image/webp": (
            len(image_bytes) >= 12 and image_bytes[:4] == b"RIFF"
            and image_bytes[8:12] == b"WEBP"
        ),
    }
    if not signatures[mime_type]:
        raise ValueError("图片内容与声明的格式不符，或文件已损坏。")
    return mime_type, encoded


def call_vision_model(image, structure_kind, client_address=None):
    api_key = resolve_api_key()
    if not api_key:
        raise VisionConfigurationError(
            "服务器尚未配置图片识别密钥，暂时无法识别图片；"
            "手动输入功能不受影响。请联系服务提供者。"
        )
    mime_type, encoded_image = decode_image_data_url(image)
    enforce_recognition_quota(client_address)

    model = os.environ.get("DEEPSEEK_MODEL", "deepseek-flash")
    endpoint = os.environ.get(
        "DEEPSEEK_API_URL", "https://api.deepseek.com/chat/completions"
    )
    if structure_kind == "tree":
        system_prompt = (
            "你负责识别图片中的二叉树，图片可能是机器生成或手绘。"
            "只输出 JSON，不要 Markdown 或解释。识别每个结点的标签和从根到孩子的连线，"
            "并区分每个结点的左孩子和右孩子。结点标签原样保留为字符串："
            "图片写整数就用数字字符串，写英文字母就用该单个字母。"
            "结点编号按从根开始的广度优先顺序，根 id 为 0，所有 id 连续。"
            "无法可靠识别时不要猜，输出 "
            '{"error":"原因"}。成功格式：'
            '{"root":0,"nodes":[{"id":0,"label":"A","left":1,"right":2},'
            '{"id":1,"label":"B","left":null,"right":null},'
            '{"id":2,"label":"8","left":null,"right":null}]}。'
            "每个结点必须恰好属于这棵树；不存在的孩子用 null。"
        )
        user_prompt = "请识别这张图片中的二叉树结构并输出 JSON。"
    else:
        system_prompt = (
            "你负责识别图片中的图结构，图片可能是机器生成或手绘。"
            "只输出 JSON，不要 Markdown 或解释。识别所有顶点标签以及每条边的端点。"
            "顶点标签原样保留为字符串：图片写整数就用数字字符串，写单个英文字母就用该字母。"
            "按图中箭头判断有向图；没有箭头的普通线段表示无向边。"
            "遇到方向或标签无法可靠辨认时，不要猜，输出 "
            '{"error":"原因"}。成功格式：'
            '{"directed":false,"vertices":["A","B","3"],'
            '"edges":[{"from":"A","to":"B"},{"from":"B","to":"3"}]}。'
            "顶点标签必须唯一，边端点必须来自 vertices。"
        )
        user_prompt = "请识别这张图片中的图结构，并判断有向或无向，输出 JSON。"
    request_payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user_prompt},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:{mime_type};base64,{encoded_image}",
                            "detail": "original",
                        },
                    },
                ],
            },
        ],
        "response_format": {"type": "json_object"},
        "thinking": {"type": "disabled"},
        "temperature": 0.1,
        "max_tokens": 4096,
        "stream": False,
    }
    request = urllib.request.Request(
        endpoint,
        data=json.dumps(request_payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            response_body = response.read(2 * 1024 * 1024 + 1)
    except urllib.error.HTTPError as exc:
        detail = exc.read(2048).decode("utf-8", errors="replace")
        raise VisionServiceError(
            f"DeepSeek API 返回 HTTP {exc.code}：{detail}"
        ) from exc
    except urllib.error.URLError as exc:
        raise VisionServiceError(f"无法连接 DeepSeek API：{exc.reason}") from exc
    except (TimeoutError, OSError) as exc:
        raise VisionServiceError(f"DeepSeek API 网络请求失败：{exc}") from exc

    if len(response_body) > 2 * 1024 * 1024:
        raise VisionServiceError("DeepSeek API 响应超过允许大小。")
    try:
        api_response = json.loads(response_body.decode("utf-8"))
        choice = api_response["choices"][0]
        content = choice["message"]["content"]
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError,
            IndexError, TypeError) as exc:
        raise VisionServiceError("DeepSeek API 返回格式无效。") from exc
    if choice.get("finish_reason") == "length":
        raise VisionServiceError("识别结果不完整，请换用更清晰或更简单的图片。")
    if not isinstance(content, str) or not content.strip():
        raise VisionServiceError("DeepSeek API 未返回可解析的 JSON 识别结果。")

    try:
        recognition = json.loads(content)
    except json.JSONDecodeError as exc:
        raise VisionServiceError("模型识别结果不是有效 JSON。") from exc
    if not isinstance(recognition, dict):
        raise VisionServiceError("模型识别结果必须为 JSON 对象。")
    if recognition.get("error"):
        raise RecognitionError(str(recognition["error"]))
    return recognition


def recognize_hand_drawn_tree(payload, client_address=None):
    recognition = call_vision_model(
        payload.get("image"), "tree", client_address
    )
    try:
        _, _, _, _, nodes = parse_tree_nodes(
            recognition.get("nodes"), recognition.get("root")
        )
    except ValueError as exc:
        raise VisionServiceError(f"视觉模型返回的树结构无效：{exc}") from exc
    return {"root": 0, "nodes": nodes}


def parse_graph_structure(vertices, raw_edges, directed):
    if not isinstance(vertices, list) or not 1 <= len(vertices) <= MAX_NODES:
        raise ValueError(f"识别结果必须包含 1 到 {MAX_NODES} 个顶点。")
    labels = [parse_label(vertex, "顶点标签")[0] for vertex in vertices]
    if len(set(labels)) != len(labels):
        raise ValueError("识别结果中的顶点标签不能重复。")
    if not isinstance(directed, bool):
        raise ValueError("识别结果必须判断图为有向或无向。")
    if (not isinstance(raw_edges, list)
            or len(raw_edges) > MAX_NODES * MAX_NODES):
        raise ValueError("识别结果的边列表无效或超过容量。")

    vertex_indices = {label: index for index, label in enumerate(labels)}
    edges = []
    seen = set()
    for edge in raw_edges:
        if not isinstance(edge, dict):
            raise ValueError("每条边必须包含 from 和 to 顶点标签。")
        if edge.get("from") is None or edge.get("to") is None:
            raise ValueError("边的端点必须引用已识别的顶点标签。")
        from_label = parse_label(edge["from"], "边端点")[0]
        to_label = parse_label(edge["to"], "边端点")[0]
        if from_label not in vertex_indices or to_label not in vertex_indices:
            raise ValueError("边的端点必须引用已识别的顶点标签。")
        from_index = vertex_indices[from_label]
        to_index = vertex_indices[to_label]
        key = ((from_index, to_index) if directed
               else tuple(sorted((from_index, to_index))))
        if key in seen:
            raise ValueError("识别结果中存在重复边。")
        seen.add(key)
        edges.append({"from": from_label, "to": to_label})
    return {"vertices": labels, "edges": edges, "directed": directed}


def recognize_graph_image(payload, client_address=None):
    recognition = call_vision_model(
        payload.get("image"), "graph", client_address
    )
    try:
        return parse_graph_structure(
            recognition.get("vertices"), recognition.get("edges"),
            recognition.get("directed")
        )
    except ValueError as exc:
        raise VisionServiceError(f"视觉模型返回的图结构无效：{exc}") from exc


def call_tree_from_structure(payload, client_address=None):
    labels, codes, proposed_left, proposed_right, _ = parse_tree_nodes(
        payload.get("nodes"), payload.get("root")
    )
    count = len(codes)
    value_buffer = int_buffer(codes)
    input_left = int_buffer(proposed_left)
    input_right = int_buffer(proposed_right)
    left = int_buffer([])
    right = int_buffer([])
    parent = int_buffer([])
    status = CORE.tree_build_from_structure(
        value_buffer, count, input_left, input_right, left, right, parent
    )
    if status != 0:
        raise ValueError("C 核心拒绝该结构：输入不是合法二叉树。")

    depth_order = int_buffer([])
    breadth_order = int_buffer([])
    depth_count = CORE.tree_traverse(left, right, count, 0, depth_order)
    breadth_count = CORE.tree_traverse(left, right, count, 1, breadth_order)
    if depth_count < 0 or breadth_count < 0:
        raise RuntimeError("C 核心验证或遍历识别后的二叉树失败。")

    return {
        "kind": "tree",
        "nodes": [
            {
                "id": index,
                "label": labels[index],
                "value": codes[index],
                "left": left[index],
                "right": right[index],
                "parent": parent[index],
            }
            for index in range(count)
        ],
        "dfs": [depth_order[index] for index in range(depth_count)],
        "bfs": [breadth_order[index] for index in range(breadth_count)],
    }


def parse_edges(value, vertices):
    if not isinstance(value, str):
        raise ValueError("边列表格式无效。")

    indices = {vertex: index for index, vertex in enumerate(vertices)}
    edges = []
    seen = set()
    for line_number, line in enumerate(value.splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        parts = line.replace(",", " ").split()
        if len(parts) != 2:
            raise ValueError(f"第 {line_number} 条边请按“起点,终点”填写。")
        from_vertex = parse_label(parts[0], f"第 {line_number} 条边的起点")[0]
        to_vertex = parse_label(parts[1], f"第 {line_number} 条边的终点")[0]
        if from_vertex not in indices or to_vertex not in indices:
            raise ValueError(f"第 {line_number} 条边引用了未列出的顶点。")
        edge = (indices[from_vertex], indices[to_vertex])
        if edge in seen:
            raise ValueError(f"第 {line_number} 条边重复。")
        seen.add(edge)
        edges.append(edge)
    if len(edges) > MAX_NODES * MAX_NODES:
        raise ValueError("边数量超过当前版本的容量。")
    return edges


def call_graph(payload, client_address=None):
    vertices, _ = parse_labels(
        payload.get("vertices"), "顶点列表", allow_duplicates=False
    )

    raw_start = payload.get("start")
    if raw_start is None or (isinstance(raw_start, str) and not raw_start.strip()):
        raise ValueError("请填写起始顶点。")
    start = parse_label(raw_start, "起始顶点")[0]
    if start not in vertices:
        raise ValueError("起始顶点必须包含在顶点列表中。")

    directed = payload.get("directed")
    if not isinstance(directed, bool):
        raise ValueError("请选择有向图或无向图。")

    edges = parse_edges(payload.get("edges", ""), vertices)
    from_buffer = int_buffer([edge[0] for edge in edges])
    to_buffer = int_buffer([edge[1] for edge in edges])
    start_index = vertices.index(start)
    output_depth = int_buffer([])
    output_breadth = int_buffer([])

    depth_count = CORE.graph_traverse(
        len(vertices), from_buffer, to_buffer, len(edges), int(directed),
        start_index, 0, output_depth
    )
    breadth_count = CORE.graph_traverse(
        len(vertices), from_buffer, to_buffer, len(edges), int(directed),
        start_index, 1, output_breadth
    )
    if depth_count < 0 or breadth_count < 0:
        raise RuntimeError("C 核心创建或遍历图失败。")

    return {
        "kind": "graph",
        "vertices": vertices,
        "edges": [
            {"from": vertices[from_index], "to": vertices[to_index]}
            for from_index, to_index in edges
        ],
        "directed": directed,
        "dfs": [vertices[output_depth[i]] for i in range(depth_count)],
        "bfs": [vertices[output_breadth[i]] for i in range(breadth_count)],
    }


def call_graph_from_structure(payload, client_address=None):
    candidate = parse_graph_structure(
        payload.get("vertices"), payload.get("edges"),
        payload.get("directed")
    )
    vertices = candidate["vertices"]
    start = payload.get("start", vertices[0])
    return call_graph({
        "vertices": ",".join(str(vertex) for vertex in vertices),
        "edges": "\n".join(
            f"{edge['from']},{edge['to']}" for edge in candidate["edges"]
        ),
        "directed": candidate["directed"],
        "start": start,
    })


class RequestHandler(BaseHTTPRequestHandler):
    def send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def request_path(self):
        """Return the route path, tolerating a hosting prefix like /studios/u/n."""
        path = self.path.split("?", 1)[0]
        marker = path.find("/api/")
        if marker > 0:
            return path[marker:]
        return path

    def do_GET(self):
        path = self.request_path()
        if path == "/favicon.ico":
            self.send_error(404)
            return
        page = PAGE.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(page)

    def do_HEAD(self):
        page = PAGE.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def do_POST(self):
        routes = {
            "/api/tree": call_tree,
            "/api/graph": call_graph,
            "/api/recognize-tree": recognize_hand_drawn_tree,
            "/api/recognize-graph": recognize_graph_image,
            "/api/tree/structure": call_tree_from_structure,
            "/api/graph/structure": call_graph_from_structure,
        }
        operation = routes.get(self.request_path())
        if operation is None:
            self.send_error(404)
            return

        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_json(400, {"error": "请求长度无效。"})
            return
        if content_length <= 0 or content_length > MAX_REQUEST_BYTES:
            self.send_json(400, {"error": "请求内容为空或过大。"})
            return

        try:
            payload = json.loads(self.rfile.read(content_length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("请求内容必须是 JSON 对象。")
            result = operation(payload, self.client_address[0])
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            self.send_json(400, {"error": str(exc)})
            return
        except VisionServiceError as exc:
            self.send_json(exc.status, {"error": str(exc)})
            return
        except RuntimeError as exc:
            self.log_error("C 核心调用失败：%s", exc)
            self.send_json(500, {"error": str(exc)})
            return

        self.send_json(200, result)


def main():
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT") or os.environ.get("APP_PORT") or "8000")
    server = ThreadingHTTPServer((host, port), RequestHandler)
    print(f"网页已启动：http://{host}:{port}")
    print("按 Ctrl+C 停止服务。")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n网页服务已停止。")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
