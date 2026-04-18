"""Unit tests for the 2D direct stiffness analysis core."""

from __future__ import annotations

import unittest

import numpy as np

from pystructcheck.analysis2d import Element2D, Node, Structure


class Element2DCoreTest(unittest.TestCase):
    """Validate element-level stiffness and transformation behavior."""

    def test_local_stiffness_matrix_shape_and_symmetry(self) -> None:
        """Local 2D frame stiffness matrix should be 6x6 and symmetric."""
        n1 = Node(0.0, 0.0)
        n2 = Node(2.0, 0.0)
        element = Element2D(
            node_i=n1,
            node_j=n2,
            area=0.01,
            elastic_modulus=210e9,
            inertia=8.333e-6,
        )

        k_local = element.get_local_stiffness()

        self.assertEqual(k_local.shape, (6, 6))
        self.assertTrue(np.allclose(k_local, k_local.T))


class Structure2DCoreTest(unittest.TestCase):
    """Validate assembly, solve and force recovery for a cantilever benchmark."""

    def _build_cantilever(self) -> tuple[Structure, float, float, float, float, float]:
        length = 2.0
        elastic_modulus = 210e9
        inertia = 8.333e-6
        area = 0.01
        tip_load = 1000.0

        node_i = Node(0.0, 0.0)
        node_i.set_restraints([True, True, True])

        node_j = Node(length, 0.0)
        node_j.set_loads([0.0, -tip_load, 0.0])

        structure = Structure()
        structure.add_node(node_i)
        structure.add_node(node_j)
        structure.add_element(
            Element2D(
                node_i=node_i,
                node_j=node_j,
                area=area,
                elastic_modulus=elastic_modulus,
                inertia=inertia,
            )
        )
        return structure, length, elastic_modulus, inertia, area, tip_load

    def test_cantilever_tip_deflection_matches_classic_solution(self) -> None:
        """Single-element cantilever should recover Euler-Bernoulli end displacement."""
        structure, length, elastic_modulus, inertia, _area, tip_load = self._build_cantilever()

        structure.assemble_global_matrices()
        structure.solve()

        node_tip = structure.nodes[1]

        expected_uy = -(tip_load * length**3) / (3.0 * elastic_modulus * inertia)
        expected_rz = -(tip_load * length**2) / (2.0 * elastic_modulus * inertia)

        self.assertAlmostEqual(node_tip.displacements[1], expected_uy, delta=abs(expected_uy) * 1e-6)
        self.assertAlmostEqual(node_tip.displacements[2], expected_rz, delta=abs(expected_rz) * 1e-6)

        assert structure.global_reactions is not None
        self.assertAlmostEqual(structure.global_reactions[1], tip_load, delta=1e-5)
        self.assertAlmostEqual(structure.global_reactions[2], tip_load * length, delta=1e-5)

    def test_recover_internal_forces_returns_local_end_actions(self) -> None:
        """Recovered local forces should satisfy cantilever end-action expectations."""
        structure, length, _elastic_modulus, _inertia, _area, tip_load = self._build_cantilever()

        structure.solve()
        recovered = structure.recover_internal_forces()

        self.assertEqual(len(recovered), 1)
        f_local = recovered[0].local_end_forces

        self.assertAlmostEqual(f_local[0], 0.0, delta=1e-5)
        self.assertAlmostEqual(abs(f_local[1]), tip_load, delta=1e-5)
        self.assertAlmostEqual(abs(f_local[4]), tip_load, delta=1e-5)
        self.assertAlmostEqual(abs(f_local[2]), tip_load * length, delta=1e-5)
        self.assertAlmostEqual(f_local[5], 0.0, delta=1e-5)


if __name__ == "__main__":
    unittest.main()
