"""Linear elastic 2D matrix analysis core (Direct Stiffness Method).

This module implements a minimal object-oriented architecture for frame/truss
analysis in 2D using three primary classes:

- ``Node``: nodal geometry, boundary conditions and nodal loads.
- ``Element2D``: 2D frame element with 6x6 stiffness and coordinate transforms.
- ``Structure``: global assembler/solver/recovery workflow.

Conventions:
- Global nodal DOF order: ``[Ux, Uy, Rz]`` for every node.
- Element DOF order: ``[uix, uiy, rzi, ujx, ujy, rzj]``.
- ``True`` in restraints means restrained (fixed) DOF.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

import numpy as np
from numpy.typing import ArrayLike, NDArray
from scipy import sparse

Vector3 = NDArray[np.float64]
Vector3Bool = NDArray[np.bool_]
Matrix66 = NDArray[np.float64]


def _as_vector3(values: ArrayLike, *, name: str) -> Vector3:
    """Convert a sequence to a float vector with shape ``(3,)``."""
    vector = np.asarray(values, dtype=np.float64)
    if vector.shape != (3,):
        raise ValueError(f"{name} must contain exactly 3 values.")
    return vector


def _as_vector3_bool(values: ArrayLike, *, name: str) -> Vector3Bool:
    """Convert a sequence to a bool vector with shape ``(3,)``."""
    vector = np.asarray(values, dtype=bool)
    if vector.shape != (3,):
        raise ValueError(f"{name} must contain exactly 3 values.")
    return vector


@dataclass(slots=True)
class Node:
    """Structural node with 3 DOF in global coordinates.

    Attributes:
        x: Global x coordinate.
        y: Global y coordinate.
        restraints: Boundary conditions by DOF ``[Ux, Uy, Rz]``.
            ``True`` means the DOF is restrained.
        loads: Applied nodal loads ``[Fx, Fy, Mz]`` in global axes.
        displacements: Solved nodal displacements ``[Ux, Uy, Rz]``.
    """

    x: float
    y: float
    restraints: Vector3Bool = field(default_factory=lambda: np.zeros(3, dtype=bool))
    loads: Vector3 = field(default_factory=lambda: np.zeros(3, dtype=np.float64))
    displacements: Vector3 = field(default_factory=lambda: np.zeros(3, dtype=np.float64))
    _index: int | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self.x = float(self.x)
        self.y = float(self.y)
        self.restraints = _as_vector3_bool(self.restraints, name="restraints")
        self.loads = _as_vector3(self.loads, name="loads")
        self.displacements = _as_vector3(self.displacements, name="displacements")

    def set_restraints(self, restraints: Sequence[bool]) -> None:
        """Set DOF restraints as ``[Ux, Uy, Rz]`` booleans."""
        self.restraints = _as_vector3_bool(restraints, name="restraints")

    def set_loads(self, loads: Sequence[float], *, accumulate: bool = False) -> None:
        """Set or accumulate nodal loads ``[Fx, Fy, Mz]``."""
        load_vector = _as_vector3(loads, name="loads")
        if accumulate:
            self.loads = self.loads + load_vector
            return
        self.loads = load_vector

    def _assign_index(self, index: int) -> None:
        self._index = int(index)

    @property
    def index(self) -> int:
        """Return node index within a structure."""
        if self._index is None:
            raise ValueError("Node is not attached to any structure.")
        return self._index

    @property
    def dof_indices(self) -> NDArray[np.int64]:
        """Return the 3 global DOF indices for this node."""
        start = 3 * self.index
        return np.array([start, start + 1, start + 2], dtype=np.int64)


@dataclass(slots=True)
class Element2D:
    """2D frame element (axial + flexural) connecting two nodes.

    Attributes:
        node_i: Initial node.
        node_j: Final node.
        area: Cross-sectional area ``A``.
        elastic_modulus: Young's modulus ``E``.
        inertia: Second moment of area ``I``.
    """

    node_i: Node
    node_j: Node
    area: float
    elastic_modulus: float
    inertia: float

    def __post_init__(self) -> None:
        self.area = float(self.area)
        self.elastic_modulus = float(self.elastic_modulus)
        self.inertia = float(self.inertia)

        if self.area <= 0.0:
            raise ValueError("area must be positive.")
        if self.elastic_modulus <= 0.0:
            raise ValueError("elastic_modulus must be positive.")
        if self.inertia <= 0.0:
            raise ValueError("inertia must be positive.")
        if self.length <= 0.0:
            raise ValueError("Element length must be positive.")

    @property
    def dx(self) -> float:
        """Return element projection in global x direction."""
        return self.node_j.x - self.node_i.x

    @property
    def dy(self) -> float:
        """Return element projection in global y direction."""
        return self.node_j.y - self.node_i.y

    @property
    def length(self) -> float:
        """Return element length."""
        return float(np.hypot(self.dx, self.dy))

    @property
    def direction_cosines(self) -> tuple[float, float]:
        """Return direction cosines ``(c, s)`` of local x axis."""
        length = self.length
        return self.dx / length, self.dy / length

    def get_local_stiffness(self) -> Matrix66:
        r"""Return the classic local 6x6 stiffness matrix for a 2D frame element.

        Matrix (DOF order ``[uix, uiy, rzi, ujx, ujy, rzj]``):

        .. math::
            k_l =
            \begin{bmatrix}
            AE/L & 0 & 0 & -AE/L & 0 & 0 \\
            0 & 12EI/L^3 & 6EI/L^2 & 0 & -12EI/L^3 & 6EI/L^2 \\
            0 & 6EI/L^2 & 4EI/L & 0 & -6EI/L^2 & 2EI/L \\
            -AE/L & 0 & 0 & AE/L & 0 & 0 \\
            0 & -12EI/L^3 & -6EI/L^2 & 0 & 12EI/L^3 & -6EI/L^2 \\
            0 & 6EI/L^2 & 2EI/L & 0 & -6EI/L^2 & 4EI/L
            \end{bmatrix}
        """
        length = self.length
        a_over_l = self.area * self.elastic_modulus / length
        e_i = self.elastic_modulus * self.inertia
        b = 12.0 * e_i / (length**3)
        c = 6.0 * e_i / (length**2)
        d = 4.0 * e_i / length
        e = 2.0 * e_i / length

        return np.array(
            [
                [a_over_l, 0.0, 0.0, -a_over_l, 0.0, 0.0],
                [0.0, b, c, 0.0, -b, c],
                [0.0, c, d, 0.0, -c, e],
                [-a_over_l, 0.0, 0.0, a_over_l, 0.0, 0.0],
                [0.0, -b, -c, 0.0, b, -c],
                [0.0, c, e, 0.0, -c, d],
            ],
            dtype=np.float64,
        )

    def get_transformation_matrix(self) -> Matrix66:
        r"""Return the 6x6 transformation matrix between global and local DOF.

        Using ``c = cos(theta)`` and ``s = sin(theta)``:

        .. math::
            T =
            \begin{bmatrix}
            c & s & 0 & 0 & 0 & 0 \\
            -s & c & 0 & 0 & 0 & 0 \\
            0 & 0 & 1 & 0 & 0 & 0 \\
            0 & 0 & 0 & c & s & 0 \\
            0 & 0 & 0 & -s & c & 0 \\
            0 & 0 & 0 & 0 & 0 & 1
            \end{bmatrix}

        Such that ``u_local = T @ u_global``.
        """
        c, s = self.direction_cosines
        return np.array(
            [
                [c, s, 0.0, 0.0, 0.0, 0.0],
                [-s, c, 0.0, 0.0, 0.0, 0.0],
                [0.0, 0.0, 1.0, 0.0, 0.0, 0.0],
                [0.0, 0.0, 0.0, c, s, 0.0],
                [0.0, 0.0, 0.0, -s, c, 0.0],
                [0.0, 0.0, 0.0, 0.0, 0.0, 1.0],
            ],
            dtype=np.float64,
        )

    def get_global_stiffness(self) -> Matrix66:
        r"""Return element stiffness in global coordinates.

        .. math::
            k_g = T^T \, k_l \, T
        """
        k_local = self.get_local_stiffness()
        transformation = self.get_transformation_matrix()
        return transformation.T @ k_local @ transformation

    def get_global_dof_indices(self) -> NDArray[np.int64]:
        """Return the element DOF map in global system (size 6)."""
        return np.concatenate((self.node_i.dof_indices, self.node_j.dof_indices)).astype(np.int64)


@dataclass(frozen=True, slots=True)
class ElementInternalForces2D:
    """Recovered element end forces in local coordinates.

    The vector order is ``[N_i, V_i, M_i, N_j, V_j, M_j]``.
    """

    element_index: int
    local_end_forces: NDArray[np.float64]

    def as_dict(self) -> dict[str, float]:
        """Serialize local end forces with explicit component names."""
        f = self.local_end_forces
        return {
            "element_index": self.element_index,
            "N_i": float(f[0]),
            "V_i": float(f[1]),
            "M_i": float(f[2]),
            "N_j": float(f[3]),
            "V_j": float(f[4]),
            "M_j": float(f[5]),
        }


class Structure:
    """Global assembler and linear solver for 2D frame/truss systems.

    Workflow:
    1. Add nodes and elements.
    2. Assemble global matrices ``K`` and ``F``.
    3. Solve reduced system ``K_ff * U_f = F_f``.
    4. Recover element local end forces.
    """

    def __init__(self) -> None:
        self.nodes: list[Node] = []
        self.elements: list[Element2D] = []

        self.global_stiffness: NDArray[np.float64] | None = None
        self.global_force: NDArray[np.float64] | None = None
        self.global_displacements: NDArray[np.float64] | None = None
        self.global_reactions: NDArray[np.float64] | None = None

    def add_node(self, node: Node) -> Node:
        """Attach a node to the structure and assign global indexing."""
        for existing in self.nodes:
            if existing is node:
                return node

        node._assign_index(len(self.nodes))
        self.nodes.append(node)
        return node

    def add_element(self, element: Element2D) -> Element2D:
        """Attach an element to the structure and register its nodes if needed."""
        self.add_node(element.node_i)
        self.add_node(element.node_j)
        self.elements.append(element)
        return element

    def assemble_global_matrices(self) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        """Assemble global stiffness matrix ``K`` and global force vector ``F``.

        The method maps each element stiffness ``k_g`` into global coordinates
        using element DOF indices and sparse COO accumulation.
        """
        if not self.nodes:
            raise ValueError("Structure must contain at least one node.")

        total_dof = 3 * len(self.nodes)

        force = np.concatenate([node.loads for node in self.nodes]).astype(np.float64)

        if not self.elements:
            stiffness = np.zeros((total_dof, total_dof), dtype=np.float64)
            self.global_stiffness = stiffness
            self.global_force = force
            return stiffness, force

        row_blocks: list[NDArray[np.int64]] = []
        col_blocks: list[NDArray[np.int64]] = []
        value_blocks: list[NDArray[np.float64]] = []

        for element in self.elements:
            dof = element.get_global_dof_indices()
            k_global = element.get_global_stiffness()
            row_blocks.append(np.repeat(dof, 6))
            col_blocks.append(np.tile(dof, 6))
            value_blocks.append(k_global.reshape(-1))

        rows = np.concatenate(row_blocks)
        cols = np.concatenate(col_blocks)
        values = np.concatenate(value_blocks)

        stiffness_sparse = sparse.coo_matrix((values, (rows, cols)), shape=(total_dof, total_dof), dtype=np.float64)
        stiffness = stiffness_sparse.toarray()

        self.global_stiffness = stiffness
        self.global_force = force
        return stiffness, force

    def solve(self) -> NDArray[np.float64]:
        """Solve the global linear system with matrix reduction.

        Solves:
            ``K_ff * U_f = F_f``

        Where ``f`` are free DOF after applying nodal restraints.
        Restrained DOF are enforced with zero displacement.
        """
        if self.global_stiffness is None or self.global_force is None:
            self.assemble_global_matrices()

        assert self.global_stiffness is not None
        assert self.global_force is not None

        fixed_mask = np.concatenate([node.restraints for node in self.nodes]).astype(bool)
        free_mask = ~fixed_mask

        if not np.any(free_mask):
            raise ValueError("At least one degree of freedom must remain free.")

        stiffness_ff = self.global_stiffness[np.ix_(free_mask, free_mask)]
        force_f = self.global_force[free_mask]

        try:
            displacements_f = np.linalg.solve(stiffness_ff, force_f)
        except np.linalg.LinAlgError as exc:
            raise np.linalg.LinAlgError(
                "Reduced stiffness matrix is singular. Verify connectivity and supports."
            ) from exc

        displacements = np.zeros_like(self.global_force)
        displacements[free_mask] = displacements_f

        reactions = self.global_stiffness @ displacements - self.global_force

        self.global_displacements = displacements
        self.global_reactions = reactions

        for node_index, node in enumerate(self.nodes):
            start = 3 * node_index
            node.displacements = displacements[start : start + 3].copy()

        return displacements

    def recover_internal_forces(self) -> list[ElementInternalForces2D]:
        """Recover local element end forces from solved displacements.

        For each element:
            1. Extract global nodal displacement vector ``u_g``.
            2. Transform to local axes ``u_l = T * u_g``.
            3. Compute local end actions ``f_l = k_l * u_l``.
        """
        if self.global_displacements is None:
            raise ValueError("Call solve() before recover_internal_forces().")

        recovered: list[ElementInternalForces2D] = []
        for index, element in enumerate(self.elements):
            dof = element.get_global_dof_indices()
            u_global = self.global_displacements[dof]
            transformation = element.get_transformation_matrix()
            u_local = transformation @ u_global
            f_local = element.get_local_stiffness() @ u_local
            recovered.append(
                ElementInternalForces2D(
                    element_index=index,
                    local_end_forces=f_local.astype(np.float64),
                )
            )

        return recovered
