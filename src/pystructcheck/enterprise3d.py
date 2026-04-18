"""Enterprise-grade 3D structural solver core (Direct Stiffness Method).

This module provides a high-performance sparse architecture for linear elastic
3D frame analysis, with the computational foundation for geometric nonlinearity
(P-Delta style tangent updates).

Core conventions:
- 6 DOF per node in global coordinates: [Ux, Uy, Uz, Rx, Ry, Rz].
- 12 DOF per frame element in local order:
  [u_i, v_i, w_i, rx_i, ry_i, rz_i, u_j, v_j, w_j, rx_j, ry_j, rz_j].
- Boundary conditions are applied with the penalty method (no row/column
  elimination).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

import numpy as np
from numpy.typing import ArrayLike, NDArray
from scipy.sparse import coo_matrix, csc_matrix, isspmatrix_csc
from scipy.sparse.linalg import spsolve

Vector3 = NDArray[np.float64]
Vector6 = NDArray[np.float64]
Vector6Bool = NDArray[np.bool_]
Matrix33 = NDArray[np.float64]
Matrix1212 = NDArray[np.float64]


def _as_vector3(values: ArrayLike, *, name: str) -> Vector3:
    vector = np.asarray(values, dtype=np.float64)
    if vector.shape != (3,):
        raise ValueError(f"{name} must contain exactly 3 values.")
    return vector


def _as_vector6(values: ArrayLike, *, name: str) -> Vector6:
    vector = np.asarray(values, dtype=np.float64)
    if vector.shape != (6,):
        raise ValueError(f"{name} must contain exactly 6 values.")
    return vector


def _as_vector6_bool(values: ArrayLike, *, name: str) -> Vector6Bool:
    vector = np.asarray(values, dtype=bool)
    if vector.shape != (6,):
        raise ValueError(f"{name} must contain exactly 6 values.")
    return vector


def _normalize(vector: NDArray[np.float64], *, name: str) -> NDArray[np.float64]:
    norm = float(np.linalg.norm(vector))
    if norm <= 0.0:
        raise ValueError(f"{name} must be non-zero.")
    return vector / norm


@dataclass(slots=True)
class Node3D:
    """3D structural node with six DOF.

    Attributes:
        x, y, z: Global coordinates.
        restraints: Boolean restraints [Ux, Uy, Uz, Rx, Ry, Rz].
        loads: Nodal load vector [Fx, Fy, Fz, Mx, My, Mz].
        prescribed_displacements: Prescribed displacements/rotations for
            restrained DOF, used by the penalty method.
        displacements: Solved nodal displacements.
    """

    x: float
    y: float
    z: float
    restraints: Vector6Bool = field(default_factory=lambda: np.zeros(6, dtype=bool))
    loads: Vector6 = field(default_factory=lambda: np.zeros(6, dtype=np.float64))
    prescribed_displacements: Vector6 = field(default_factory=lambda: np.zeros(6, dtype=np.float64))
    displacements: Vector6 = field(default_factory=lambda: np.zeros(6, dtype=np.float64))
    _index: int | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self.x = float(self.x)
        self.y = float(self.y)
        self.z = float(self.z)
        self.restraints = _as_vector6_bool(self.restraints, name="restraints")
        self.loads = _as_vector6(self.loads, name="loads")
        self.prescribed_displacements = _as_vector6(
            self.prescribed_displacements,
            name="prescribed_displacements",
        )
        self.displacements = _as_vector6(self.displacements, name="displacements")

    def set_restraints(self, restraints: Sequence[bool]) -> None:
        """Set DOF restraints as [Ux, Uy, Uz, Rx, Ry, Rz]."""
        self.restraints = _as_vector6_bool(restraints, name="restraints")

    def set_loads(self, loads: Sequence[float], *, accumulate: bool = False) -> None:
        """Set or accumulate nodal loads [Fx, Fy, Fz, Mx, My, Mz]."""
        load_vector = _as_vector6(loads, name="loads")
        if accumulate:
            self.loads = self.loads + load_vector
            return
        self.loads = load_vector

    def set_prescribed_displacements(self, values: Sequence[float]) -> None:
        """Set prescribed displacement/rotation values for restrained DOF."""
        self.prescribed_displacements = _as_vector6(values, name="prescribed_displacements")

    def _assign_index(self, index: int) -> None:
        self._index = int(index)

    @property
    def index(self) -> int:
        """Return node index inside solver storage."""
        if self._index is None:
            raise ValueError("Node3D is not attached to any Enterprise3DSolver.")
        return self._index

    @property
    def dof_indices(self) -> NDArray[np.int64]:
        """Return global DOF indices for this node (size 6)."""
        start = 6 * self.index
        return np.array([start, start + 1, start + 2, start + 3, start + 4, start + 5], dtype=np.int64)


@dataclass(slots=True)
class FrameElement3D:
    """3D space-frame element with 12x12 exact local elastic stiffness.

    Required mechanical properties:
    - A: area
    - E: Young modulus
    - G: shear modulus
    - Iy, Iz: principal bending inertias
    - J: Saint-Venant torsional constant

    Orientation:
    - Local x axis is aligned with node_i -> node_j.
    - Local y/z are constructed from a reference vector plus optional roll angle
      around local x (beta/roll_angle).
    """

    node_i: Node3D
    node_j: Node3D
    area: float
    elastic_modulus: float
    shear_modulus: float
    inertia_y: float
    inertia_z: float
    torsional_constant: float
    reference_vector: Vector3 | None = None
    roll_angle: float = 0.0
    distributed_load_y: float = 0.0
    distributed_load_z: float = 0.0

    def __post_init__(self) -> None:
        self.area = float(self.area)
        self.elastic_modulus = float(self.elastic_modulus)
        self.shear_modulus = float(self.shear_modulus)
        self.inertia_y = float(self.inertia_y)
        self.inertia_z = float(self.inertia_z)
        self.torsional_constant = float(self.torsional_constant)
        self.roll_angle = float(self.roll_angle)
        self.distributed_load_y = float(self.distributed_load_y)
        self.distributed_load_z = float(self.distributed_load_z)

        if self.reference_vector is not None:
            self.reference_vector = _as_vector3(self.reference_vector, name="reference_vector")

        if self.area <= 0.0:
            raise ValueError("area must be positive.")
        if self.elastic_modulus <= 0.0:
            raise ValueError("elastic_modulus must be positive.")
        if self.shear_modulus <= 0.0:
            raise ValueError("shear_modulus must be positive.")
        if self.inertia_y <= 0.0:
            raise ValueError("inertia_y must be positive.")
        if self.inertia_z <= 0.0:
            raise ValueError("inertia_z must be positive.")
        if self.torsional_constant <= 0.0:
            raise ValueError("torsional_constant must be positive.")
        if self.length <= 0.0:
            raise ValueError("Element length must be positive.")

    @property
    def dx(self) -> float:
        return self.node_j.x - self.node_i.x

    @property
    def dy(self) -> float:
        return self.node_j.y - self.node_i.y

    @property
    def dz(self) -> float:
        return self.node_j.z - self.node_i.z

    @property
    def length(self) -> float:
        return float(np.sqrt(self.dx**2 + self.dy**2 + self.dz**2))

    def get_local_axes(self) -> tuple[Vector3, Vector3, Vector3]:
        """Build a right-handed local basis (x, y, z).

        Transformation theory:
        1) Local x is the normalized element axis.
        2) A reference vector is projected onto the normal plane of x to define
           an initial y direction.
        3) Local z is created by cross product x x y.
        4) A roll rotation beta around x is applied to rotate y/z into the
           principal section orientation.

        This avoids singular orientation for arbitrary 3D member directions.
        """
        ex = _normalize(np.array([self.dx, self.dy, self.dz], dtype=np.float64), name="element axis")

        if self.reference_vector is not None:
            ref = _normalize(np.array(self.reference_vector, dtype=np.float64), name="reference_vector")
            if abs(float(np.dot(ref, ex))) > 0.999:
                raise ValueError("reference_vector is nearly parallel to element axis.")
        else:
            candidate = np.array([0.0, 0.0, 1.0], dtype=np.float64)
            if abs(float(np.dot(candidate, ex))) > 0.9:
                candidate = np.array([0.0, 1.0, 0.0], dtype=np.float64)
            ref = candidate

        ey0 = ref - np.dot(ref, ex) * ex
        ey0 = _normalize(ey0, name="projected reference vector")
        ez0 = _normalize(np.cross(ex, ey0), name="local z")

        cos_b = float(np.cos(self.roll_angle))
        sin_b = float(np.sin(self.roll_angle))

        ey = cos_b * ey0 + sin_b * ez0
        ez = -sin_b * ey0 + cos_b * ez0

        # Re-orthonormalize for numerical robustness.
        ez = _normalize(np.cross(ex, ey), name="rolled local z")
        ey = _normalize(np.cross(ez, ex), name="rolled local y")

        return ex, ey, ez

    def get_rotation_matrix_3x3(self) -> Matrix33:
        """Return 3x3 direction-cosine matrix (global -> local).

        If u_g is a global vector, local components are:
            u_l = R * u_g
        """
        ex, ey, ez = self.get_local_axes()
        return np.vstack((ex, ey, ez)).astype(np.float64)

    def get_transformation_matrix(self) -> Matrix1212:
        """Return 12x12 transformation matrix for translations and rotations."""
        r = self.get_rotation_matrix_3x3()
        t = np.zeros((12, 12), dtype=np.float64)
        for start in (0, 3, 6, 9):
            t[start : start + 3, start : start + 3] = r
        return t

    def get_local_stiffness(self) -> Matrix1212:
        """Return exact 12x12 local elastic stiffness for a 3D frame element.

        Includes axial, torsional and biaxial bending terms (Euler-Bernoulli).

        DOF order:
            [u_i, v_i, w_i, rx_i, ry_i, rz_i, u_j, v_j, w_j, rx_j, ry_j, rz_j]
        """
        length = self.length

        a = self.area * self.elastic_modulus / length
        t = self.shear_modulus * self.torsional_constant / length

        by = 12.0 * self.elastic_modulus * self.inertia_y / (length**3)
        cy = 6.0 * self.elastic_modulus * self.inertia_y / (length**2)
        dy = 4.0 * self.elastic_modulus * self.inertia_y / length
        ey = 2.0 * self.elastic_modulus * self.inertia_y / length

        bz = 12.0 * self.elastic_modulus * self.inertia_z / (length**3)
        cz = 6.0 * self.elastic_modulus * self.inertia_z / (length**2)
        dz = 4.0 * self.elastic_modulus * self.inertia_z / length
        ez = 2.0 * self.elastic_modulus * self.inertia_z / length

        k = np.zeros((12, 12), dtype=np.float64)

        # Axial terms.
        k[0, 0] = a
        k[0, 6] = -a
        k[6, 0] = -a
        k[6, 6] = a

        # Torsional terms.
        k[3, 3] = t
        k[3, 9] = -t
        k[9, 3] = -t
        k[9, 9] = t

        # Bending in local x-y plane (v-rz, inertia_z).
        idx_v = np.array([1, 5, 7, 11], dtype=np.int64)
        kv = np.array(
            [
                [bz, cz, -bz, cz],
                [cz, dz, -cz, ez],
                [-bz, -cz, bz, -cz],
                [cz, ez, -cz, dz],
            ],
            dtype=np.float64,
        )
        k[np.ix_(idx_v, idx_v)] += kv

        # Bending in local x-z plane (w-ry, inertia_y).
        idx_w = np.array([2, 4, 8, 10], dtype=np.int64)
        kw = np.array(
            [
                [by, -cy, -by, -cy],
                [-cy, dy, cy, ey],
                [-by, cy, by, cy],
                [-cy, ey, cy, dy],
            ],
            dtype=np.float64,
        )
        k[np.ix_(idx_w, idx_w)] += kw

        return k

    def get_local_geometric_stiffness(self, axial_force: float) -> Matrix1212:
        """Return geometric stiffness contribution (P-Delta foundation).

        This matrix provides a tangent-stiffness base for geometric nonlinearity.
        The axial force sign convention is user-defined; compressive force usually
        reduces effective lateral stiffness in iterative formulations.
        """
        p = float(axial_force)
        if p == 0.0:
            return np.zeros((12, 12), dtype=np.float64)

        length = self.length
        factor = p / (30.0 * length)
        l2 = length * length

        kg_plane = factor * np.array(
            [
                [36.0, 3.0 * length, -36.0, 3.0 * length],
                [3.0 * length, 4.0 * l2, -3.0 * length, -1.0 * l2],
                [-36.0, -3.0 * length, 36.0, -3.0 * length],
                [3.0 * length, -1.0 * l2, -3.0 * length, 4.0 * l2],
            ],
            dtype=np.float64,
        )

        kg = np.zeros((12, 12), dtype=np.float64)

        idx_v = np.array([1, 5, 7, 11], dtype=np.int64)
        kg[np.ix_(idx_v, idx_v)] += kg_plane

        idx_w = np.array([2, 4, 8, 10], dtype=np.int64)
        sign_flip = np.diag([1.0, -1.0, 1.0, -1.0])
        kg_w = sign_flip @ kg_plane @ sign_flip
        kg[np.ix_(idx_w, idx_w)] += kg_w

        return kg

    def get_global_stiffness(self, *, include_geometric: bool = False, axial_force: float = 0.0) -> Matrix1212:
        """Return global element stiffness matrix.

        k_global = T^T * (k_local + k_geometric) * T
        """
        k_local = self.get_local_stiffness()
        if include_geometric:
            k_local = k_local + self.get_local_geometric_stiffness(axial_force)

        transformation = self.get_transformation_matrix()
        return transformation.T @ k_local @ transformation

    def get_local_consistent_load_vector(self) -> NDArray[np.float64]:
        """Return local consistent nodal load vector for uniform qy and qz.

        qy acts in local y, qz in local z. Positive/negative values follow the
        local axis sign convention.
        """
        length = self.length
        f = np.zeros(12, dtype=np.float64)

        if self.distributed_load_y != 0.0:
            qy = self.distributed_load_y
            f[1] += qy * length / 2.0
            f[5] += qy * length**2 / 12.0
            f[7] += qy * length / 2.0
            f[11] -= qy * length**2 / 12.0

        if self.distributed_load_z != 0.0:
            qz = self.distributed_load_z
            f[2] += qz * length / 2.0
            f[4] -= qz * length**2 / 12.0
            f[8] += qz * length / 2.0
            f[10] += qz * length**2 / 12.0

        return f

    def get_global_dof_indices(self) -> NDArray[np.int64]:
        """Return global DOF map (size 12)."""
        return np.concatenate((self.node_i.dof_indices, self.node_j.dof_indices)).astype(np.int64)


@dataclass(frozen=True, slots=True)
class FrameEndForces3D:
    """Recovered local element end forces.

    Vector order:
    [N_i, Vy_i, Vz_i, T_i, My_i, Mz_i, N_j, Vy_j, Vz_j, T_j, My_j, Mz_j]
    """

    element_index: int
    local_end_forces: NDArray[np.float64]

    def as_dict(self) -> dict[str, float]:
        f = self.local_end_forces
        return {
            "element_index": self.element_index,
            "N_i": float(f[0]),
            "Vy_i": float(f[1]),
            "Vz_i": float(f[2]),
            "T_i": float(f[3]),
            "My_i": float(f[4]),
            "Mz_i": float(f[5]),
            "N_j": float(f[6]),
            "Vy_j": float(f[7]),
            "Vz_j": float(f[8]),
            "T_j": float(f[9]),
            "My_j": float(f[10]),
            "Mz_j": float(f[11]),
        }


class Enterprise3DSolver:
    """High-performance sparse solver for 3D frame systems.

    Features:
    - 6 DOF per node, 12x12 frame elements.
    - Sparse COO assembly and CSC solve.
    - Penalty boundary conditions.
    - Iterative geometric-stiffness foundation for future nonlinear workflows.
    """

    def __init__(
        self,
        *,
        penalty_factor: float = 1.0e15,
        use_geometric_stiffness: bool = False,
    ) -> None:
        if penalty_factor <= 0.0:
            raise ValueError("penalty_factor must be positive.")

        self.penalty_factor = float(penalty_factor)
        self.use_geometric_stiffness = bool(use_geometric_stiffness)

        self.nodes: list[Node3D] = []
        self.elements: list[FrameElement3D] = []

        self.global_stiffness: csc_matrix | None = None
        self.global_force: NDArray[np.float64] | None = None
        self.global_displacements: NDArray[np.float64] | None = None
        self.global_reactions: NDArray[np.float64] | None = None

    @property
    def total_dof(self) -> int:
        return 6 * len(self.nodes)

    def add_node(self, node: Node3D) -> Node3D:
        """Attach a node and assign indexing if not present."""
        for existing in self.nodes:
            if existing is node:
                return node

        node._assign_index(len(self.nodes))
        self.nodes.append(node)
        return node

    def add_element(self, element: FrameElement3D) -> FrameElement3D:
        """Attach an element and auto-register its nodes."""
        self.add_node(element.node_i)
        self.add_node(element.node_j)
        self.elements.append(element)
        return element

    def assemble_sparse_system(self, axial_forces: dict[int, float] | None = None) -> tuple[csc_matrix, NDArray[np.float64]]:
        """Assemble sparse global stiffness and force vectors.

        Assembly strategy:
        - Element stiffness is generated in global coordinates.
        - COO triplets are concatenated for fast insertion.
        - Duplicates are merged during COO -> CSC conversion.

        Returns:
            (K_csc, F) where K is sparse and F is dense vector.
        """
        if not self.nodes:
            raise ValueError("Solver must contain at least one node.")

        total_dof = self.total_dof
        force = np.concatenate([node.loads for node in self.nodes]).astype(np.float64)

        if not self.elements:
            stiffness = coo_matrix((total_dof, total_dof), dtype=np.float64).tocsc()
            self.global_stiffness = stiffness
            self.global_force = force
            return stiffness, force

        row_blocks: list[NDArray[np.int64]] = []
        col_blocks: list[NDArray[np.int64]] = []
        value_blocks: list[NDArray[np.float64]] = []

        for element_index, element in enumerate(self.elements):
            dof = element.get_global_dof_indices()
            axial_force = 0.0 if axial_forces is None else float(axial_forces.get(element_index, 0.0))

            k_global = element.get_global_stiffness(
                include_geometric=self.use_geometric_stiffness and axial_forces is not None,
                axial_force=axial_force,
            )

            row_blocks.append(np.repeat(dof, 12))
            col_blocks.append(np.tile(dof, 12))
            value_blocks.append(k_global.reshape(-1))

            local_consistent = element.get_local_consistent_load_vector()
            if np.any(local_consistent):
                transformation = element.get_transformation_matrix()
                global_consistent = transformation.T @ local_consistent
                force[dof] += global_consistent

        rows = np.concatenate(row_blocks)
        cols = np.concatenate(col_blocks)
        values = np.concatenate(value_blocks)

        stiffness_coo = coo_matrix((values, (rows, cols)), shape=(total_dof, total_dof), dtype=np.float64)
        stiffness_csc = stiffness_coo.tocsc()

        self.global_stiffness = stiffness_csc
        self.global_force = force
        return stiffness_csc, force

    def apply_penalty_boundary_conditions(
        self,
        stiffness: csc_matrix,
        force: NDArray[np.float64],
    ) -> tuple[csc_matrix, NDArray[np.float64]]:
        """Apply supports using penalty terms on restrained DOF.

        For each restrained DOF r:
            K_rr <- K_rr + alpha
            F_r  <- F_r + alpha * u_prescribed
        """
        if not isspmatrix_csc(stiffness):
            stiffness = stiffness.tocsc()

        k_mod = stiffness.tolil(copy=True)
        f_mod = force.copy()

        for node in self.nodes:
            dof = node.dof_indices
            for local_idx, restrained in enumerate(node.restraints):
                if not restrained:
                    continue
                global_dof = int(dof[local_idx])
                prescribed = float(node.prescribed_displacements[local_idx])
                k_mod[global_dof, global_dof] = k_mod[global_dof, global_dof] + self.penalty_factor
                f_mod[global_dof] = f_mod[global_dof] + self.penalty_factor * prescribed

        return k_mod.tocsc(), f_mod

    def solve(self, *, geometric_iterations: int = 1, tolerance: float = 1.0e-6) -> NDArray[np.float64]:
        """Solve KU=F with sparse direct solver and penalty supports.

        If geometric_iterations > 1 and use_geometric_stiffness=True, a basic
        fixed-point tangent update is used with recovered axial force estimates.
        """
        if geometric_iterations <= 0:
            raise ValueError("geometric_iterations must be >= 1.")

        if not self.use_geometric_stiffness or geometric_iterations == 1:
            stiffness, force = self.assemble_sparse_system()
            k_penalty, f_penalty = self.apply_penalty_boundary_conditions(stiffness, force)
            displacements = np.asarray(spsolve(k_penalty, f_penalty), dtype=np.float64)
            self._commit_solution(displacements, stiffness=stiffness, force=force)
            return displacements

        axial_forces: dict[int, float] = {}
        last_displacements: NDArray[np.float64] | None = None
        committed_stiffness: csc_matrix | None = None
        committed_force: NDArray[np.float64] | None = None

        for _ in range(geometric_iterations):
            stiffness, force = self.assemble_sparse_system(axial_forces=axial_forces)
            committed_stiffness = stiffness
            committed_force = force

            k_penalty, f_penalty = self.apply_penalty_boundary_conditions(stiffness, force)
            displacements = np.asarray(spsolve(k_penalty, f_penalty), dtype=np.float64)

            if last_displacements is not None:
                numerator = float(np.linalg.norm(displacements - last_displacements))
                denominator = max(float(np.linalg.norm(displacements)), 1.0)
                if numerator / denominator < tolerance:
                    break

            recovered = self._recover_internal_forces_from(displacements)
            axial_forces = {
                item.element_index: 0.5 * (item.local_end_forces[0] - item.local_end_forces[6])
                for item in recovered
            }
            last_displacements = displacements

        assert committed_stiffness is not None
        assert committed_force is not None
        self._commit_solution(displacements, stiffness=committed_stiffness, force=committed_force)
        return displacements

    def _commit_solution(
        self,
        displacements: NDArray[np.float64],
        *,
        stiffness: csc_matrix,
        force: NDArray[np.float64],
    ) -> None:
        self.global_stiffness = stiffness
        self.global_force = force
        self.global_displacements = displacements
        self.global_reactions = np.asarray(stiffness @ displacements - force, dtype=np.float64)

        for node_index, node in enumerate(self.nodes):
            start = 6 * node_index
            node.displacements = displacements[start : start + 6].copy()

    def _recover_internal_forces_from(self, displacements: NDArray[np.float64]) -> list[FrameEndForces3D]:
        recovered: list[FrameEndForces3D] = []

        for element_index, element in enumerate(self.elements):
            dof = element.get_global_dof_indices()
            u_global = displacements[dof]
            transformation = element.get_transformation_matrix()
            u_local = transformation @ u_global

            f_local = element.get_local_stiffness() @ u_local
            f_local = f_local - element.get_local_consistent_load_vector()

            recovered.append(
                FrameEndForces3D(
                    element_index=element_index,
                    local_end_forces=f_local.astype(np.float64),
                )
            )

        return recovered

    def recover_internal_forces(self) -> list[FrameEndForces3D]:
        """Recover local end forces using the last solved displacement field."""
        if self.global_displacements is None:
            raise ValueError("Call solve() before recover_internal_forces().")
        return self._recover_internal_forces_from(self.global_displacements)
