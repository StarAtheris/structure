"""Unit tests for enterprise-grade 3D sparse solver core."""

from __future__ import annotations

import unittest

import numpy as np
from scipy.sparse import isspmatrix_csc

from pystructcheck.enterprise3d import Enterprise3DSolver, FrameElement3D, Node3D


class FrameElement3DTest(unittest.TestCase):
    """Validate local matrix and orientation transformation in 3D."""

    def test_local_stiffness_is_12x12_and_symmetric(self) -> None:
        """Frame local stiffness should have exact 12x12 symmetric layout."""
        ni = Node3D(0.0, 0.0, 0.0)
        nj = Node3D(2.5, 0.0, 0.0)

        element = FrameElement3D(
            node_i=ni,
            node_j=nj,
            area=0.015,
            elastic_modulus=210e9,
            shear_modulus=80e9,
            inertia_y=8.1e-6,
            inertia_z=7.6e-6,
            torsional_constant=2.2e-5,
        )

        k_local = element.get_local_stiffness()

        self.assertEqual(k_local.shape, (12, 12))
        self.assertTrue(np.allclose(k_local, k_local.T))

    def test_rotation_matrix_is_orthonormal(self) -> None:
        """Direction-cosine matrix should remain orthonormal for skew members."""
        ni = Node3D(1.0, -2.0, 0.5)
        nj = Node3D(4.0, 1.0, 3.0)

        element = FrameElement3D(
            node_i=ni,
            node_j=nj,
            area=0.010,
            elastic_modulus=210e9,
            shear_modulus=80e9,
            inertia_y=6.0e-6,
            inertia_z=5.0e-6,
            torsional_constant=1.8e-5,
            reference_vector=np.array([0.0, 0.0, 1.0]),
            roll_angle=0.3,
        )

        r = element.get_rotation_matrix_3x3()
        identity = np.eye(3)

        self.assertTrue(np.allclose(r @ r.T, identity, atol=1e-10))


class Enterprise3DSolverTest(unittest.TestCase):
    """Validate sparse assembly, penalty supports and cantilever response."""

    def _build_cantilever(self) -> tuple[Enterprise3DSolver, float, float, float, float]:
        length = 3.0
        load = 1200.0
        elastic_modulus = 210e9
        inertia = 8.333e-6

        ni = Node3D(0.0, 0.0, 0.0)
        ni.set_restraints([True, True, True, True, True, True])

        nj = Node3D(length, 0.0, 0.0)
        nj.set_loads([0.0, -load, 0.0, 0.0, 0.0, 0.0])

        element = FrameElement3D(
            node_i=ni,
            node_j=nj,
            area=0.012,
            elastic_modulus=elastic_modulus,
            shear_modulus=80e9,
            inertia_y=inertia,
            inertia_z=inertia,
            torsional_constant=2.0e-5,
        )

        solver = Enterprise3DSolver(penalty_factor=1.0e15)
        solver.add_element(element)
        return solver, length, load, elastic_modulus, inertia

    def test_assemble_sparse_system_returns_csc_matrix(self) -> None:
        """Assembly must return sparse CSC matrix and dense force vector."""
        solver, _length, _load, _elastic_modulus, _inertia = self._build_cantilever()
        stiffness, force = solver.assemble_sparse_system()

        self.assertTrue(isspmatrix_csc(stiffness))
        self.assertEqual(stiffness.shape, (12, 12))
        self.assertEqual(force.shape, (12,))
        self.assertGreater(stiffness.nnz, 0)

    def test_cantilever_tip_deflection_with_penalty_method(self) -> None:
        """Sparse solve + penalty supports should match classic beam deflection."""
        solver, length, load, elastic_modulus, inertia = self._build_cantilever()
        solver.solve()

        tip = solver.nodes[1]
        expected_uy = -(load * length**3) / (3.0 * elastic_modulus * inertia)

        self.assertAlmostEqual(tip.displacements[1], expected_uy, delta=abs(expected_uy) * 1e-6)

        root = solver.nodes[0]
        self.assertTrue(np.all(np.abs(root.displacements) < 1e-8))

        assert solver.global_reactions is not None
        self.assertAlmostEqual(solver.global_reactions[1], load, delta=1e-3)
        self.assertAlmostEqual(solver.global_reactions[5], load * length, delta=1e-3)

    def test_recover_internal_forces_returns_12_components(self) -> None:
        """Recovered element forces should contain full 12 local end components."""
        solver, length, load, _elastic_modulus, _inertia = self._build_cantilever()
        solver.solve()

        recovered = solver.recover_internal_forces()
        self.assertEqual(len(recovered), 1)

        f = recovered[0].local_end_forces
        self.assertEqual(f.shape, (12,))

        shear_i = float(np.hypot(f[1], f[2]))
        shear_j = float(np.hypot(f[7], f[8]))
        moment_i = float(np.hypot(f[4], f[5]))

        self.assertAlmostEqual(shear_i, load, delta=1e-3)
        self.assertAlmostEqual(shear_j, load, delta=1e-3)
        self.assertAlmostEqual(moment_i, load * length, delta=1e-3)


if __name__ == "__main__":
    unittest.main()
