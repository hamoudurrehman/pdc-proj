#include "ppsp.hpp"
#include <algorithm>
#include <fstream>
#include <sstream>
#include <random>
#include <stdexcept>
#include <tuple>

namespace pdc {
namespace {
std::uint64_t number(const std::string& s) {
    if (s.empty() || s.find_first_not_of("0123456789") != std::string::npos)
        throw std::runtime_error("Expected a nonnegative integer, got: " + s);
    std::size_t end = 0;
    auto v = std::stoull(s, &end);
    if (end != s.size()) throw std::runtime_error("Invalid integer: " + s);
    return v;
}
std::vector<std::string> words(const std::string& line) {
    std::istringstream in(line);
    std::vector<std::string> out;
    std::string word;
    while (in >> word) {
        if (word[0] == '#' || word[0] == '%') break;
        out.push_back(word);
    }
    return out;
}
} // namespace

Graph make_graph(std::size_t n, const std::vector<Edge>& input) {
    if (n == 0 || n > std::numeric_limits<Vertex>::max())
        throw std::runtime_error("Vertex count must be in [1, UINT32_MAX]");
    // Reserve INF exclusively for unreachable; every simple path must fit.
    const Distance max_weight = (INF - 1) / std::max<std::size_t>(n - 1, 1);
    std::vector<Edge> edges;
    if (input.size() > edges.max_size() / 2) throw std::runtime_error("Too many edges");
    edges.reserve(input.size() * 2);
    for (auto e : input) {
        if (e.u >= n || e.v >= n) throw std::runtime_error("Edge vertex out of range");
        if (e.w == 0 || e.w > max_weight)
            throw std::runtime_error("Weights must be positive and keep simple paths below INF");
        if (e.u == e.v) continue; // positive self-loops cannot improve distances
        edges.push_back(e);
        edges.push_back({e.v, e.u, e.w});
    }
    std::sort(edges.begin(), edges.end(), [](const Edge& a, const Edge& b) {
        return std::tie(a.u, a.v, a.w) < std::tie(b.u, b.v, b.w);
    });
    edges.erase(std::unique(edges.begin(), edges.end(), [](const Edge& a, const Edge& b) {
        return a.u == b.u && a.v == b.v;
    }), edges.end()); // minimum parallel edge is first after sorting
    Graph g;
    g.n = n;
    g.offset.assign(n + 1, 0);
    g.neighbor.reserve(edges.size());
    g.weight.reserve(edges.size());
    for (auto e : edges) {
        ++g.offset[e.u + 1];
        g.neighbor.push_back(e.v);
        g.weight.push_back(e.w);
        g.unit_weight = g.unit_weight && e.w == 1;
    }
    for (std::size_t i = 1; i <= n; ++i) g.offset[i] += g.offset[i - 1];
    return g;
}

Graph load_graph(const std::string& path, const std::string& format, bool unit_weights) {
    if (format != "edge" && format != "dimacs" && format != "snap")
        throw std::runtime_error("Graph format must be edge, dimacs or snap");
    std::ifstream in(path);
    if (!in) throw std::runtime_error("Cannot open graph: " + path);
    std::size_t n = 0, declared = 0;
    bool header = false;
    std::vector<Edge> edges;
    std::string line;
    while (std::getline(in, line)) {
        auto t = words(line);
        if (t.empty() || (format == "dimacs" && t[0] == "c")) continue;
        if (format == "snap") {
            if (t.size() != 2) throw std::runtime_error("Expected SNAP edge: u v");
            auto u = number(t[0]), v = number(t[1]);
            if (std::max(u, v) >= std::numeric_limits<Vertex>::max())
                throw std::runtime_error("SNAP IDs must fit below UINT32_MAX");
            n = std::max(n, std::size_t(std::max(u, v) + 1));
            edges.push_back({static_cast<Vertex>(u), static_cast<Vertex>(v), 1});
            continue;
        }
        if (!header) {
            if (format == "dimacs") {
                if (t.size() != 4 || t[0] != "p" || t[1] != "sp")
                    throw std::runtime_error("Expected DIMACS header: p sp N M");
                n = number(t[2]); declared = number(t[3]);
            } else {
                if (t.size() != 2) throw std::runtime_error("Expected graph header: N M");
                n = number(t[0]); declared = number(t[1]);
            }
            if (!n || n > std::numeric_limits<Vertex>::max())
                throw std::runtime_error("Invalid vertex count");
            header = true;
            continue;
        }
        const std::size_t shift = format == "dimacs" ? 1 : 0;
        if (t.size() != 3 + shift || (shift && t[0] != "a"))
            throw std::runtime_error("Expected edge: u v weight (DIMACS: a u v weight)");
        auto u = number(t[shift]), v = number(t[shift + 1]), w = number(t[shift + 2]);
        if (shift) {
            if (!u || !v) throw std::runtime_error("DIMACS vertex IDs start at 1");
            --u; --v;
        }
        if (u >= n || v >= n) throw std::runtime_error("Edge vertex out of range");
        if (w == 0 || w >= INF) throw std::runtime_error("Invalid positive edge weight");
        edges.push_back({static_cast<Vertex>(u), static_cast<Vertex>(v), unit_weights ? 1 : w});
        if (edges.size() > declared) throw std::runtime_error("More edges than declared");
    }
    if (format != "snap" && (!header || edges.size() != declared))
        throw std::runtime_error("Missing header or edge count mismatch");
    return make_graph(n, edges);
}

void save_graph(const Graph& g, const std::string& path) {
    std::ofstream out(path);
    if (!out) throw std::runtime_error("Cannot write graph: " + path);
    out << "# Undirected CSR exported as one edge per pair; zero-based IDs\n";
    out << g.n << ' ' << g.neighbor.size() / 2 << '\n';
    for (std::size_t u = 0; u < g.n; ++u)
        for (auto e = g.offset[u]; e < g.offset[u + 1]; ++e)
            if (u < g.neighbor[e]) out << u << ' ' << g.neighbor[e] << ' ' << g.weight[e] << '\n';
    if (!out) throw std::runtime_error("Graph write failed: " + path);
}

void randomize_weights(Graph& g, Distance maximum, std::uint64_t seed) {
    if (!maximum || maximum > (INF - 1) / std::max<std::size_t>(1, g.n - 1))
        throw std::runtime_error("Random weight bound cannot represent all simple paths");
    std::mt19937_64 rng(seed);
    std::uniform_int_distribution<Distance> weight(1, maximum);
    g.unit_weight = true;
    // Assign after symmetrizing/deduplicating: both arcs of an edge get the SAME
    // weight, and duplicate input arcs do not bias the random distribution.
    for (std::size_t u = 0; u < g.n; ++u)
        for (auto e = g.offset[u]; e < g.offset[u + 1]; ++e) {
            auto v = g.neighbor[e];
            if (u >= v) continue;
            auto w = weight(rng);
            g.weight[e] = w;
            auto reverse = std::lower_bound(g.neighbor.begin() + g.offset[v],
                g.neighbor.begin() + g.offset[v + 1], static_cast<Vertex>(u));
            g.weight[std::size_t(reverse - g.neighbor.begin())] = w;
            g.unit_weight = g.unit_weight && w == 1;
        }
}

std::vector<Query> load_queries(const std::string& path, std::size_t n) {
    std::ifstream in(path);
    if (!in) throw std::runtime_error("Cannot open queries: " + path);
    std::vector<Query> out;
    std::string line;
    while (std::getline(in, line)) {
        auto t = words(line);
        if (t.empty()) continue;
        if (t.size() != 2) throw std::runtime_error("Expected query: source target (zero-based)");
        auto s = number(t[0]), d = number(t[1]);
        if (s >= n || d >= n) throw std::runtime_error("Query vertex out of range");
        out.push_back({static_cast<Vertex>(s), static_cast<Vertex>(d)});
    }
    return out;
}

Graph largest_component(const Graph& g, std::vector<Vertex>& old_to_new) {
    const Vertex missing = std::numeric_limits<Vertex>::max();
    old_to_new.assign(g.n, missing);
    std::vector<bool> seen(g.n, false);
    std::vector<Vertex> best, queue;
    for (std::size_t root = 0; root < g.n; ++root) {
        if (seen[root]) continue;
        queue.clear(); queue.push_back(static_cast<Vertex>(root)); seen[root] = true;
        for (std::size_t i = 0; i < queue.size(); ++i) {
            auto u = queue[i];
            for (auto e = g.offset[u]; e < g.offset[u + 1]; ++e) {
                auto v = g.neighbor[e];
                if (!seen[v]) { seen[v] = true; queue.push_back(v); }
            }
        }
        if (queue.size() > best.size()) best = queue;
    }
    std::sort(best.begin(), best.end());
    for (std::size_t i = 0; i < best.size(); ++i) old_to_new[best[i]] = static_cast<Vertex>(i);
    std::vector<Edge> edges;
    for (auto u : best)
        for (auto e = g.offset[u]; e < g.offset[u + 1]; ++e)
            if (u < g.neighbor[e]) edges.push_back({old_to_new[u], old_to_new[g.neighbor[e]], g.weight[e]});
    return make_graph(best.size(), edges);
}

void check_query(const Graph& g, Query q) {
    if (q.source >= g.n || q.target >= g.n) throw std::runtime_error("Query vertex out of range");
}
void check_options(const Options& opt) {
    if (opt.threads < 1 || opt.threads > 1024) throw std::runtime_error("Threads must be in [1, 1024]");
    if (!opt.delta || opt.delta >= INF) throw std::runtime_error("Delta must be in [1, INF)");
    if (!opt.edge_grain) throw std::runtime_error("Edge grain must be positive");
    if (opt.schedule != "static" && opt.schedule != "dynamic" && opt.schedule != "guided")
        throw std::runtime_error("Schedule must be static, dynamic or guided");
    if (opt.batch_kernel != "bids" && opt.batch_kernel != "balanced")
        throw std::runtime_error("Batch kernel must be bids or balanced");
    if (opt.upstream_step != "delta" && opt.upstream_step != "rho" && opt.upstream_step != "bellman-ford")
        throw std::runtime_error("Upstream step must be delta, rho or bellman-ford");
    if (!opt.upstream_rho || opt.upstream_source_limit < 2 || opt.upstream_source_limit > 31)
        throw std::runtime_error("Upstream rho must be positive and source limit must be in [2,31]");
}
void add_stats(Stats& a, const Stats& b) {
    a.edges_scanned += b.edges_scanned; a.vertices_expanded += b.vertices_expanded;
    a.rounds += b.rounds; a.parallel_rounds += b.parallel_rounds;
    a.deferred_queries += b.deferred_queries;
}
} // namespace pdc
