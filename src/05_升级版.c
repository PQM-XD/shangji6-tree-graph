/*
 * 程序名称：二叉树与图的创建和遍历核心
 * 功能概述：提供二叉搜索树创建、按已确认孩子关系建立普通二叉树、
 *           二叉树深度/广度优先遍历，以及图的 DFS/BFS 接口。
 * 运行方式：由 web_app.py 编译为动态库并调用；在项目根目录运行
 *           python src\web_app.py 后访问 http://127.0.0.1:8000。
 * 输入格式：网页可手动输入结点序列或上传机器生成/手绘的树图、图；
 *           结点标签允许整数或单个英文字母，字母由服务层映射为字符
 *           编码后按整数处理；用户确认识别出的结构后由本核心校验和遍历。
 * 依赖文件：src\web_app.py、src\index.html；Python 标准库和 GCC。
 * 编译环境：Windows，GCC，C11。
 * 编写者：潘齐茂  学号：25009300121  日期：2026-11-25
 *
 * 数据结构说明：
 * TreeNode.value 保存结点整数；id 对应输入顺序中的唯一编号；left/right
 * 指针连接链式二叉搜索树；sequence_index 保存顺序存储的数组下标。
 * 单次最多处理 128 个结点；顺序存储下标超出数组范围时会报告失败。
 *
 * 功能调用关系（浏览器“创建并遍历”按钮触发）：
 *   选择“二叉搜索树” -> POST /api/tree -> call_tree
 *     -> tree_build -> tree_traverse（深度优先和广度优先）
 *   选择“二叉树” -> POST /api/recognize-tree（DeepSeek 视觉 API）
 *     -> 人工校对 -> POST /api/tree/structure
 *     -> tree_build_from_structure -> tree_traverse
 *   选择“图” -> POST /api/recognize-graph（DeepSeek 视觉 API）
 *     -> 人工校对 -> POST /api/graph/structure -> call_graph
 *   手动输入“图” -> POST /api/graph -> call_graph
 *     -> graph_traverse（深度优先和广度优先）
 *   GET / -> RequestHandler.do_GET -> src\index.html
 */

#include <stddef.h>

#define MAX_NODES 128

#if defined(_WIN32)
#define CORE_API __declspec(dllexport)
#else
#define CORE_API __attribute__((visibility("default")))
#endif

typedef struct TreeNode {
    int value;
    int id;
    int sequence_index;
    struct TreeNode *left;
    struct TreeNode *right;
} TreeNode;

/*
 * 功能：按输入次序建立链式二叉搜索树，并记录顺序存储下标。
 * 参数：values/count 为输入；left/right/parent/sequence_index 为输出数组。
 * 返回：0 成功，-1 参数或数量无效，-2 顺序存储下标超出容量；
 *       返回 -2 时输出数组均重置为 -1。
 * 副作用：不修改全局变量，不读写文件。
 * 调用者：Python call_tree()；输出的索引供网页绘图和遍历使用。
 */
CORE_API int tree_build(const int *values, int count,
                        int *left, int *right, int *parent,
                        int *sequence_index)
{
    TreeNode nodes[MAX_NODES];
    TreeNode *root;
    int i;

    if (values == NULL || left == NULL || right == NULL || parent == NULL ||
        sequence_index == NULL || count < 1 || count > MAX_NODES) {
        return -1;
    }

    for (i = 0; i < count; i++) {
        nodes[i].value = values[i];
        nodes[i].id = i;
        nodes[i].sequence_index = -1;
        nodes[i].left = NULL;
        nodes[i].right = NULL;
        left[i] = -1;
        right[i] = -1;
        parent[i] = -1;
        // FIX-02: Initialize sequence indices for deterministic error outputs.
        sequence_index[i] = -1;
    }

    /* 指针连接保留链式结构，位置编号同时呈现顺序存储下标。 */
    root = &nodes[0];
    root->sequence_index = 1;
    for (i = 1; i < count; i++) {
        TreeNode *current = root;

        while (1) {
            int goes_left = values[i] < current->value;
            int child_index = current->sequence_index * 2 + !goes_left;
            TreeNode **child = goes_left ? &current->left : &current->right;

            if (child_index >= MAX_NODES) {
                int j;

                for (j = 0; j < count; j++) {
                    left[j] = -1;
                    right[j] = -1;
                    parent[j] = -1;
                    sequence_index[j] = -1;
                }
                return -2;
            }
            if (*child == NULL) {
                *child = &nodes[i];
                nodes[i].sequence_index = child_index;
                parent[i] = current->id;
                break;
            }
            current = *child;
        }
    }

    for (i = 0; i < count; i++) {
        if (nodes[i].left != NULL) {
            left[i] = nodes[i].left->id;
        }
        if (nodes[i].right != NULL) {
            right[i] = nodes[i].right->id;
        }
        sequence_index[i] = nodes[i].sequence_index;
    }

    return 0;
}

/*
 * 功能：按先序递归收集二叉树结点编号。
 * 参数：current 为当前结点；left/right 为孩子编号；order/length 为输出。
 * 返回：无；结果写入 order，并递增 length。
 * 副作用：不修改全局变量，不读写文件。
 * 调用者：tree_traverse() 和本函数递归调用。
 */
static void tree_visit_depth_first(int current, const int *left,
                                   const int *right, int *order, int *length)
{
    if (current == -1) {
        return;
    }

    order[*length] = current;
    (*length)++;
    tree_visit_depth_first(left[current], left, right, order, length);
    tree_visit_depth_first(right[current], left, right, order, length);
}

// FIX-01: Reject non-trees before DFS/BFS can omit, repeat, or loop on nodes.
/*
 * Ensure traversal receives one complete tree rooted at node 0. Range checks
 * are performed by the caller before this helper inspects child indices.
 */
static int tree_has_valid_structure(const int *left, const int *right,
                                    int count)
{
    int parent_count[MAX_NODES] = {0};
    int visited[MAX_NODES] = {0};
    int queue[MAX_NODES];
    int front = 0;
    int rear = 0;
    int i;

    for (i = 0; i < count; i++) {
        int children[2] = {left[i], right[i]};
        int side;

        for (side = 0; side < 2; side++) {
            int child = children[side];

            if (child != -1) {
                parent_count[child]++;
                if (parent_count[child] > 1) {
                    return 0;
                }
            }
        }
    }

    if (parent_count[0] != 0) {
        return 0;
    }
    for (i = 1; i < count; i++) {
        if (parent_count[i] != 1) {
            return 0;
        }
    }

    queue[rear++] = 0;
    visited[0] = 1;
    while (front < rear) {
        int current = queue[front++];
        int children[2] = {left[current], right[current]};
        int side;

        for (side = 0; side < 2; side++) {
            int child = children[side];

            if (child != -1) {
                if (visited[child]) {
                    return 0;
                }
                visited[child] = 1;
                queue[rear++] = child;
            }
        }
    }

    return rear == count;
}

/*
 * Build a general binary tree from a reviewed child-index representation.
 * The node IDs must be contiguous and node 0 must be the root.
 */
CORE_API int tree_build_from_structure(const int *values, int count,
                                       const int *input_left,
                                       const int *input_right,
                                       int *left, int *right, int *parent)
{
    int i;

    if (values == NULL || input_left == NULL || input_right == NULL ||
        left == NULL || right == NULL || parent == NULL ||
        count < 1 || count > MAX_NODES) {
        return -1;
    }

    for (i = 0; i < count; i++) {
        left[i] = input_left[i];
        right[i] = input_right[i];
        parent[i] = -1;
    }

    for (i = 0; i < count; i++) {
        if (left[i] < -1 || left[i] >= count ||
            right[i] < -1 || right[i] >= count) {
            goto invalid_tree;
        }
    }
    if (!tree_has_valid_structure(left, right, count)) {
        goto invalid_tree;
    }

    for (i = 0; i < count; i++) {
        if (left[i] != -1) {
            parent[left[i]] = i;
        }
        if (right[i] != -1) {
            parent[right[i]] = i;
        }
    }

    return 0;

invalid_tree:
    for (i = 0; i < count; i++) {
        left[i] = -1;
        right[i] = -1;
        parent[i] = -1;
    }
    return -1;
}

/*
 * 功能：使用递归或队列遍历已建立的二叉树。
 * 参数：left/right/count 描述树；breadth_first 选择 BFS；order 接收编号。
 * 返回：遍历结点数；参数或结点编号无效时返回 -1。
 * 副作用：不修改全局变量，不读写文件。
 * 调用者：Python call_tree()，分别请求深度和广度优先结果。
 */
CORE_API int tree_traverse(const int *left, const int *right, int count,
                           int breadth_first, int *order)
{
    int i;
    int length = 0;

    if (left == NULL || right == NULL || order == NULL ||
        count < 1 || count > MAX_NODES ||
        (breadth_first != 0 && breadth_first != 1)) {
        return -1;
    }

    for (i = 0; i < count; i++) {
        if (left[i] < -1 || left[i] >= count ||
            right[i] < -1 || right[i] >= count) {
            return -1;
        }
    }
    if (!tree_has_valid_structure(left, right, count)) {
        return -1;
    }

    if (!breadth_first) {
        tree_visit_depth_first(0, left, right, order, &length);
        return length;
    }

    {
        int queue[MAX_NODES];
        int front = 0;
        int rear = 0;

        queue[rear++] = 0;
        while (front < rear) {
            int current = queue[front++];

            order[length++] = current;
            if (left[current] != -1) {
                queue[rear++] = left[current];
            }
            if (right[current] != -1) {
                queue[rear++] = right[current];
            }
        }
    }

    return length;
}

/*
 * 功能：递归访问当前顶点可达且尚未访问的邻接顶点。
 * 参数：current/count/adjacency 描述图；visited/order/length 记录遍历状态。
 * 返回：无；结果写入 order，并递增 length。
 * 副作用：只修改本次调用的 visited/order/length，不读写文件。
 * 调用者：graph_traverse() 和本函数递归调用。
 */
static void graph_visit_depth_first(int current, int count,
                                    int adjacency[MAX_NODES][MAX_NODES],
                                    int *visited, int *order, int *length)
{
    int neighbor;

    visited[current] = 1;
    order[*length] = current;
    (*length)++;

    for (neighbor = 0; neighbor < count; neighbor++) {
        if (adjacency[current][neighbor] && !visited[neighbor]) {
            graph_visit_depth_first(neighbor, count, adjacency,
                                    visited, order, length);
        }
    }
}

/*
 * 功能：构造邻接矩阵，并按指定方式遍历图的所有连通/可达部分。
 * 参数：顶点数、边端点编号、方向、起点和遍历方式；order 接收顶点编号。
 * 返回：访问顶点数；参数或边端点无效时返回 -1。
 * 副作用：只使用本地矩阵和数组，不修改全局变量、不读写文件。
 * 调用者：Python call_graph()，分别请求深度和广度优先结果。
 */
CORE_API int graph_traverse(int vertex_count,
                            const int *edge_from, const int *edge_to,
                            int edge_count, int directed, int start_index,
                            int breadth_first, int *order)
{
    int adjacency[MAX_NODES][MAX_NODES] = {{0}};
    int visited[MAX_NODES] = {0};
    int length = 0;
    int i;

    if (edge_count < 0 || edge_count > MAX_NODES * MAX_NODES ||
        vertex_count < 1 || vertex_count > MAX_NODES ||
        (edge_count > 0 && (edge_from == NULL || edge_to == NULL)) ||
        order == NULL || start_index < 0 || start_index >= vertex_count ||
        (directed != 0 && directed != 1) ||
        (breadth_first != 0 && breadth_first != 1)) {
        return -1;
    }

    for (i = 0; i < edge_count; i++) {
        int from = edge_from[i];
        int to = edge_to[i];

        if (from < 0 || from >= vertex_count ||
            to < 0 || to >= vertex_count) {
            return -1;
        }
        adjacency[from][to] = 1;
        if (!directed) {
            adjacency[to][from] = 1;
        }
    }

    /* 从指定顶点开始；若图不连通，再按顶点输入顺序遍历其余分量。 */
    for (i = 0; i < vertex_count; i++) {
        int seed = i;

        if (i == 0) {
            seed = start_index;
        } else if (i <= start_index) {
            seed = i - 1;
        }

        if (visited[seed]) {
            continue;
        }

        if (!breadth_first) {
            graph_visit_depth_first(seed, vertex_count, adjacency,
                                    visited, order, &length);
        } else {
            int queue[MAX_NODES];
            int front = 0;
            int rear = 0;

            visited[seed] = 1;
            queue[rear++] = seed;
            while (front < rear) {
                int current = queue[front++];
                int neighbor;

                order[length++] = current;
                for (neighbor = 0; neighbor < vertex_count; neighbor++) {
                    if (adjacency[current][neighbor] && !visited[neighbor]) {
                        visited[neighbor] = 1;
                        queue[rear++] = neighbor;
                    }
                }
            }
        }
    }

    return length;
}
