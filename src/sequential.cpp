#include "ppsp.hpp"
#include <algorithm>
#include <functional>
#include <stdexcept>

namespace pdc {
namespace {
void push(std::vector<HeapEntry>& h, Distance d, Vertex v) {
    h.emplace_back(d, v);
    std::push_heap(h.begin(), h.end(), std::greater<HeapEntry>());
}
HeapEntry pop(std::vector<HeapEntry>& h) {
    std::pop_heap(h.begin(), h.end(), std::greater<HeapEntry>());
    auto e = h.back(); h.pop_back(); return e;
}
void set_distance(SequentialWorkspace& ws, int side, Vertex v, Distance d) {
    if (ws.distance[side][v] == INF) ws.touched[side].push_back(v);
    ws.distance[side][v] = d;
    push(ws.heap[side], d, v);
}
void discard_stale(SequentialWorkspace& ws, int side) {
    auto& h = ws.heap[side];
    while (!h.empty() && h.front().first != ws.distance[side][h.front().second]) pop(h);
}
} // namespace

SequentialWorkspace make_sequential_workspace(std::size_t n) {
    SequentialWorkspace ws;
    for (int d = 0; d < 2; ++d) ws.distance[d].assign(n, INF);
    return ws;
}

Result sequential_search(const Graph& g, Query q, SequentialWorkspace& ws,
                         bool bidirectional, std::uint64_t cap) {
    check_query(g, q);
    if (ws.distance[0].size() != g.n || ws.distance[1].size() != g.n)
        throw std::runtime_error("Sequential workspace size mismatch");
    for (int side = 0; side < 2; ++side) {
        for (auto v : ws.touched[side]) ws.distance[side][v] = INF;
        ws.touched[side].clear(); ws.heap[side].clear();
    }
    Result out;
    if (q.source == q.target) { out.distance = 0; return out; }
    set_distance(ws, 0, q.source, 0);
    if (bidirectional) set_distance(ws, 1, q.target, 0);
    Distance mu = INF;
    while (true) {
        discard_stale(ws, 0);
        if (ws.heap[0].empty()) break;
        int side = 0;
        if (bidirectional) {
            discard_stale(ws, 1);
            if (ws.heap[1].empty()) break;
            if (add_distance(ws.heap[0].front().first, ws.heap[1].front().first) >= mu) break;
            side = ws.heap[0].front().first <= ws.heap[1].front().first ? 0 : 1;
        }
        auto [du, u] = pop(ws.heap[side]);
        if (!bidirectional && u == q.target) { mu = du; break; }
        ++out.stats.vertices_expanded;
        for (auto e = g.offset[u]; e < g.offset[u + 1]; ++e) {
            if (cap && out.stats.edges_scanned >= cap) {
                out.complete = false; out.distance = mu; return out;
            }
            ++out.stats.edges_scanned;
            auto v = g.neighbor[e];
            auto candidate = add_distance(du, g.weight[e]);
            if (candidate < ws.distance[side][v]) set_distance(ws, side, v, candidate);
            // Consider tentative paths as well as settled vertices. Stopping at
            // the first discovered intersection alone is not valid for weights.
            if (bidirectional) mu = std::min(mu, add_distance(ws.distance[side][v], ws.distance[1 - side][v]));
        }
    }
    out.distance = mu;
    return out;
}

BFSWorkspace make_bfs_workspace(std::size_t n) {
    BFSWorkspace ws;
    ws.distance.assign(n, INF);
    return ws;
}

Result bfs_search(const Graph& g, Query q, BFSWorkspace& ws) {
    check_query(g, q);
    if (!g.unit_weight) throw std::runtime_error("BFS requires unit weights");
    if (ws.distance.size() != g.n) throw std::runtime_error("BFS workspace size mismatch");
    auto& dist = ws.distance;
    auto& queue = ws.queue;
    for (auto v : queue) dist[v] = INF;
    queue.clear();
    Result result;
    queue.push_back(q.source); dist[q.source] = 0;
    for (std::size_t i = 0; i < queue.size(); ++i) {
        auto u = queue[i];
        if (u == q.target) { result.distance = dist[u]; return result; }
        ++result.stats.vertices_expanded;
        for (auto e = g.offset[u]; e < g.offset[u + 1]; ++e) {
            ++result.stats.edges_scanned;
            auto v = g.neighbor[e];
            if (dist[v] == INF) { dist[v] = dist[u] + 1; queue.push_back(v); }
        }
    }
    return result;
}

Distance bfs_distance(const Graph& g, Query q) {
    auto ws = make_bfs_workspace(g.n);
    return bfs_search(g, q, ws).distance;
}

std::vector<Distance> reference_distances(const Graph& g, Vertex source) {
    check_query(g, {source, source});
    std::vector<Distance> distances(g.n, INF);
    distances[source] = 0;
    if (g.unit_weight) {
        std::vector<Vertex> queue = {source};
        for (std::size_t i = 0; i < queue.size(); ++i) {
            auto u = queue[i];
            for (auto e = g.offset[u]; e < g.offset[u + 1]; ++e) {
                auto v = g.neighbor[e];
                if (distances[v] == INF) { distances[v] = distances[u] + 1; queue.push_back(v); }
            }
        }
    } else {
        std::vector<HeapEntry> heap;
        push(heap, 0, source);
        while (!heap.empty()) {
            auto [du, u] = pop(heap);
            if (du != distances[u]) continue;
            for (auto e = g.offset[u]; e < g.offset[u + 1]; ++e) {
                auto v = g.neighbor[e];
                auto candidate = add_distance(du, g.weight[e]);
                if (candidate < distances[v]) { distances[v] = candidate; push(heap, candidate, v); }
            }
        }
    }
    return distances;
}
} // namespace pdc
