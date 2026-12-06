from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from ..bolt_dict_deploy.contracts import DictionaryEdition, SynonymEdgeSpec
from ..bolt_grade_norm import BoltGradeNormService
from .contracts import RewriteBranch, RewriteTreeResult


@dataclass(frozen=True)
class CompiledSynGraph:
    edition_id: int
    config_hash: str
    adjacency: dict[str, tuple[SynonymEdgeSpec, ...]]
    broken_cycles: tuple[tuple[str, ...], ...]


def find_tarjan_sccs(nodes: list[str], adj: dict[str, list[str]]) -> list[list[str]]:
    """Tarjan's algorithm finding all strongly connected components deterministically."""
    index_counter = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    sccs: list[list[str]] = []

    def strongconnect(node: str) -> None:
        nonlocal index_counter
        indices[node] = index_counter
        lowlink[node] = index_counter
        index_counter += 1
        stack.append(node)
        on_stack.add(node)

        for nbr in sorted(adj.get(node, ())):
            if nbr not in indices:
                strongconnect(nbr)
                lowlink[node] = min(lowlink[node], lowlink[nbr])
            elif nbr in on_stack:
                lowlink[node] = min(lowlink[node], indices[nbr])

        if lowlink[node] == indices[node]:
            comp: list[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                comp.append(member)
                if member == node:
                    break
            sccs.append(sorted(comp))

    for n in sorted(nodes):
        if n not in indices:
            strongconnect(n)
    return sccs


class FastenerRewriteGraphEngine:
    """Compiles SCC-free fastener synonym graphs and executes bounded beam expansion."""

    def __init__(self, grade_service: BoltGradeNormService) -> None:
        self._grade_service = grade_service

    def compile_graph(self, edition: DictionaryEdition) -> CompiledSynGraph:
        raw_adj: dict[str, list[str]] = defaultdict(list)
        all_nodes: set[str] = set()
        for edge in edition.synonym_edges:
            all_nodes.add(edge.src)
            all_nodes.add(edge.dst)
            raw_adj[edge.src].append(edge.dst)

        sccs = find_tarjan_sccs(list(all_nodes), raw_adj)
        broken_cycles: list[tuple[str, ...]] = []
        scc_rank: dict[str, int] = {}
        cyclic_edges_to_drop: set[tuple[str, str]] = set()

        for comp in sccs:
            has_self_loop = len(comp) == 1 and comp[0] in raw_adj.get(comp[0], ())
            if len(comp) > 1 or has_self_loop:
                broken_cycles.append(tuple(comp))
                comp_set = set(comp)
                # Build DFS tree inside SCC ordering by lowest cost so only cycle-closing back-edges are cut
                scc_edges = [
                    e for e in edition.synonym_edges if e.src in comp_set and e.dst in comp_set
                ]
                local_adj: dict[str, list[SynonymEdgeSpec]] = defaultdict(list)
                for e in sorted(scc_edges, key=lambda item: (item.cost, item.src, item.dst)):
                    local_adj[e.src].append(e)
                vis_state: dict[str, int] = {}

                def _cut_back_edges(u: str) -> None:
                    vis_state[u] = 1
                    for edge in local_adj.get(u, ()):
                        v = edge.dst
                        if v == u or vis_state.get(v, 0) == 1:
                            cyclic_edges_to_drop.add((edge.src, edge.dst))
                        elif vis_state.get(v, 0) == 0:
                            _cut_back_edges(v)
                    vis_state[u] = 2

                for member in sorted(
                    comp,
                    key=lambda m: (
                        min((e.cost for e in local_adj.get(m, ()) if e.dst != m), default=999.0),
                        m,
                    ),
                ):
                    if vis_state.get(member, 0) == 0:
                        _cut_back_edges(member)

        dag_adj: dict[str, list[SynonymEdgeSpec]] = defaultdict(list)
        for edge in edition.synonym_edges:
            if (edge.src, edge.dst) in cyclic_edges_to_drop:
                continue
            dag_adj[edge.src].append(edge)

        frozen_adj = {
            node: tuple(sorted(edges, key=lambda e: (e.cost, e.dst)))
            for node, edges in dag_adj.items()
        }
        return CompiledSynGraph(
            edition_id=edition.edition_id,
            config_hash=edition.config_hash,
            adjacency=frozen_adj,
            broken_cycles=tuple(broken_cycles),
        )

    def expand_beam(
        self,
        graph: CompiledSynGraph,
        seed_term: str,
        source_grade: str,
        beam_width: int,
        max_hops: int,
        cache_hit: bool,
    ) -> RewriteTreeResult:
        accepted: list[RewriteBranch] = []
        blocked_downgrades: list[dict[str, str]] = []
        beam: list[tuple[float, str, tuple[str, ...], str, bool]] = [
            (0.0, seed_term, (seed_term,), source_grade, False)
        ]
        beam_truncated = False

        for hop in range(1, max_hops + 1):
            next_level: list[tuple[float, str, tuple[str, ...], str, bool]] = []
            for cum_cost, curr_node, path, curr_grade, curr_up in beam:
                for edge in graph.adjacency.get(curr_node, ()):
                    if edge.dst in path:
                        continue
                    cmp_res = self._grade_service.compare_strength(source_grade, edge.grade)
                    # Block tensile/proof-load strength downgrade during rewrite expansion
                    if cmp_res.is_downgrade:
                        blocked_downgrades.append(
                            {
                                "source_term": curr_node,
                                "target_term": edge.dst,
                                "source_grade": source_grade,
                                "target_grade": edge.grade,
                                "reason": "TENSILE_DOWNGRADE_FORBIDDEN",
                            }
                        )
                        continue
                    new_cost = round(cum_cost + edge.cost, 6)
                    new_path = path + (edge.dst,)
                    is_up = curr_up or cmp_res.is_upgrade
                    branch = RewriteBranch(
                        source_term=seed_term,
                        target_term=edge.dst,
                        target_grade=edge.grade,
                        hop_count=hop,
                        cumulative_cost=new_cost,
                        path_nodes=new_path,
                        is_upgrade=is_up,
                    )
                    accepted.append(branch)
                    next_level.append((new_cost, edge.dst, new_path, edge.grade, is_up))

            if not next_level:
                break
            next_level.sort(key=lambda item: (item[0], item[1]))
            if len(next_level) > beam_width:
                beam_truncated = True
            beam = next_level[:beam_width]

        accepted.sort(key=lambda b: (b.cumulative_cost, b.hop_count, b.target_term))
        return RewriteTreeResult(
            edition_id=graph.edition_id,
            config_hash=graph.config_hash,
            seed_term=seed_term,
            source_grade=source_grade,
            branches=tuple(accepted[:beam_width]),
            blocked_downgrades=tuple(blocked_downgrades),
            broken_cycles=graph.broken_cycles,
            cache_hit=cache_hit,
            beam_truncated=beam_truncated,
        )
