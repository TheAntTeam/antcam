//! Python bindings for the SolidCraft kernel.
//!
//! Scope: STEP import, opaque B-rep bodies, display meshes with face ids and edge
//! polylines, and a few geometry queries. The B-rep never leaves Rust.

use std::sync::{Arc, Mutex};

use ndarray::Array2;
use numpy::{PyArray1, PyArray2};
use pyo3::exceptions::{PyIOError, PyRuntimeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::PyDict;
use solidcraft_geom::{Mesh, Vec3};
use solidcraft_kernel::{
    Body, EdgeCircle, FaceSurface, ImportedBody, StepImport, StepReading, edge_circles,
    face_surface,
};

const MIN_FACE_TOL_MM: f64 = 1e-3;

fn kernel_err(err: impl std::fmt::Display) -> PyErr {
    PyRuntimeError::new_err(err.to_string())
}

fn io_err(err: std::io::Error) -> PyErr {
    PyIOError::new_err(err.to_string())
}

fn step_text(data: &[u8]) -> PyResult<String> {
    std::str::from_utf8(data)
        .map(str::to_owned)
        .map_err(|err| PyValueError::new_err(format!("STEP file is not UTF-8: {err}")))
}

fn vec2_array<T, const N: usize>(py: Python<'_>, rows: &[[T; N]]) -> PyResult<Py<PyArray2<T>>>
where
    T: numpy::Element + Copy,
{
    let mut flat = Vec::with_capacity(rows.len() * N);
    for row in rows {
        flat.extend_from_slice(row);
    }
    let array = Array2::from_shape_vec((rows.len(), N), flat)
        .map_err(|err| PyRuntimeError::new_err(err.to_string()))?;
    Ok(PyArray2::from_owned_array(py, array).unbind())
}

fn vec3_dict(py: Python<'_>, value: Vec3) -> PyResult<Py<PyDict>> {
    let dict = PyDict::new(py);
    dict.set_item("x", value.x)?;
    dict.set_item("y", value.y)?;
    dict.set_item("z", value.z)?;
    Ok(dict.unbind())
}

fn face_surface_dict(py: Python<'_>, surface: FaceSurface) -> PyResult<Py<PyDict>> {
    let dict = PyDict::new(py);
    match surface {
        FaceSurface::Plane { normal, point } => {
            dict.set_item("kind", "plane")?;
            dict.set_item("normal", vec3_dict(py, normal.vec())?)?;
            dict.set_item("point", vec3_dict(py, point)?)?;
        }
        FaceSurface::Cylinder {
            origin,
            axis,
            radius,
        } => {
            dict.set_item("kind", "cylinder")?;
            dict.set_item("origin", vec3_dict(py, origin)?)?;
            dict.set_item("axis", vec3_dict(py, axis.vec())?)?;
            dict.set_item("radius", radius)?;
        }
        FaceSurface::Cone {
            apex,
            axis,
            half_angle,
        } => {
            dict.set_item("kind", "cone")?;
            dict.set_item("apex", vec3_dict(py, apex)?)?;
            dict.set_item("axis", vec3_dict(py, axis.vec())?)?;
            dict.set_item("half_angle", half_angle)?;
        }
        FaceSurface::Sphere { center, radius } => {
            dict.set_item("kind", "sphere")?;
            dict.set_item("center", vec3_dict(py, center)?)?;
            dict.set_item("radius", radius)?;
        }
        FaceSurface::Torus {
            center,
            axis,
            major,
            minor,
        } => {
            dict.set_item("kind", "torus")?;
            dict.set_item("center", vec3_dict(py, center)?)?;
            dict.set_item("axis", vec3_dict(py, axis.vec())?)?;
            dict.set_item("major", major)?;
            dict.set_item("minor", minor)?;
        }
    }
    Ok(dict.unbind())
}

fn polyline_is_line(points: &[Vec3], tolerance_mm: f64) -> bool {
    if points.len() <= 2 {
        return true;
    }
    let start = points[0];
    let end = *points.last().expect("non-empty polyline");
    let chord = end - start;
    let length = chord.len();
    if length <= tolerance_mm {
        return false;
    }
    let direction = chord * (1.0 / length);
    points[1..points.len() - 1]
        .iter()
        .all(|point| (*point - start).cross(direction).len() <= tolerance_mm)
}

fn edge_circle_dict(py: Python<'_>, circle: EdgeCircle) -> PyResult<Py<PyDict>> {
    let dict = PyDict::new(py);
    dict.set_item("center", vec3_dict(py, circle.center)?)?;
    dict.set_item("axis", vec3_dict(py, circle.axis.vec())?)?;
    dict.set_item("radius", circle.radius)?;
    dict.set_item("start", vec3_dict(py, circle.start)?)?;
    dict.set_item("end", vec3_dict(py, circle.end)?)?;
    dict.set_item("angle", circle.angle)?;
    Ok(dict.unbind())
}

fn points_array(py: Python<'_>, points: &[Vec3]) -> PyResult<Py<PyArray2<f64>>> {
    let mut flat = Vec::with_capacity(points.len() * 3);
    for p in points {
        flat.extend_from_slice(&[p.x, p.y, p.z]);
    }
    let array = Array2::from_shape_vec((points.len(), 3), flat)
        .map_err(|err| PyRuntimeError::new_err(err.to_string()))?;
    Ok(PyArray2::from_owned_array(py, array).unbind())
}

/// Display mesh of one B-rep body.
///
/// `tri_face[i]` is the B-rep face index of triangle `i`, so viewport picking
/// can map a triangle back to a face without guessing.
#[pyclass(module = "antcam_solidcraft")]
pub struct MeshPy {
    positions: Py<PyArray2<f64>>,
    normals: Py<PyArray2<f64>>,
    triangles: Py<PyArray2<u32>>,
    tri_face: Py<PyArray1<u32>>,
    edges: Vec<Py<PyArray2<f64>>>,
    edge_faces: Vec<Vec<u32>>,
    vertex_count: usize,
    triangle_count: usize,
}

impl MeshPy {
    fn from_mesh(py: Python<'_>, mesh: Mesh) -> PyResult<Self> {
        let positions = points_array(py, &mesh.positions)?;
        let normals = points_array(py, &mesh.normals)?;
        let triangles = vec2_array(py, &mesh.triangles)?;
        let tri_face = PyArray1::from_vec(py, mesh.tri_face.clone()).unbind();
        let edges = mesh
            .edges
            .iter()
            .map(|edge| points_array(py, edge))
            .collect::<PyResult<Vec<_>>>()?;
        Ok(Self {
            positions,
            normals,
            triangles,
            tri_face,
            edges,
            edge_faces: mesh.edge_faces.clone(),
            vertex_count: mesh.positions.len(),
            triangle_count: mesh.triangles.len(),
        })
    }
}

#[pymethods]
impl MeshPy {
    #[getter]
    fn positions(&self, py: Python<'_>) -> Py<PyArray2<f64>> {
        self.positions.clone_ref(py)
    }

    #[getter]
    fn normals(&self, py: Python<'_>) -> Py<PyArray2<f64>> {
        self.normals.clone_ref(py)
    }

    #[getter]
    fn triangles(&self, py: Python<'_>) -> Py<PyArray2<u32>> {
        self.triangles.clone_ref(py)
    }

    #[getter]
    fn tri_face(&self, py: Python<'_>) -> Py<PyArray1<u32>> {
        self.tri_face.clone_ref(py)
    }

    #[getter]
    fn edges(&self, py: Python<'_>) -> Vec<Py<PyArray2<f64>>> {
        self.edges.iter().map(|edge| edge.clone_ref(py)).collect()
    }

    #[getter]
    fn edge_faces(&self) -> Vec<Vec<u32>> {
        self.edge_faces.clone()
    }

    fn face_edges(&self, face_index: u32) -> Vec<usize> {
        self.edge_faces
            .iter()
            .enumerate()
            .filter(|(_, faces)| faces.contains(&face_index))
            .map(|(index, _)| index)
            .collect()
    }

    fn __repr__(&self) -> String {
        format!(
            "Mesh(vertices={}, triangles={}, edges={})",
            self.vertex_count,
            self.triangle_count,
            self.edges.len()
        )
    }
}

#[pyclass(module = "antcam_solidcraft")]
pub struct FaceInfoPy {
    #[pyo3(get)]
    index: usize,
    #[pyo3(get)]
    area: f64,
    #[pyo3(get)]
    centroid: (f64, f64, f64),
    #[pyo3(get)]
    plane_normal: Option<(f64, f64, f64)>,
    #[pyo3(get)]
    normal: Option<(f64, f64, f64)>,
    #[pyo3(get)]
    radial_dot: Option<f64>,
    surface: Option<Py<PyDict>>,
}

#[pymethods]
impl FaceInfoPy {
    #[getter]
    fn surface(&self, py: Python<'_>) -> Option<Py<PyDict>> {
        self.surface.as_ref().map(|surface| surface.clone_ref(py))
    }

    fn __repr__(&self) -> String {
        format!("FaceInfo(index={}, area={:.3})", self.index, self.area)
    }
}

#[pyclass(module = "antcam_solidcraft")]
pub struct EdgeInfoPy {
    #[pyo3(get)]
    index: usize,
    #[pyo3(get)]
    mid: (f64, f64, f64),
    #[pyo3(get)]
    length: f64,
    #[pyo3(get)]
    curve_kind: String,
    points: Py<PyArray2<f64>>,
    circle: Option<Py<PyDict>>,
}

#[pymethods]
impl EdgeInfoPy {
    #[getter]
    fn points(&self, py: Python<'_>) -> Py<PyArray2<f64>> {
        self.points.clone_ref(py)
    }

    #[getter]
    fn circle(&self, py: Python<'_>) -> Option<Py<PyDict>> {
        self.circle.as_ref().map(|circle| circle.clone_ref(py))
    }

    fn __repr__(&self) -> String {
        format!("EdgeInfo(index={}, length={:.3})", self.index, self.length)
    }
}

#[derive(Clone)]
struct FaceData {
    index: usize,
    area: f64,
    centroid: Vec3,
    plane_normal: Option<Vec3>,
    normal: Option<Vec3>,
    radial_dot: Option<f64>,
    surface: Option<FaceSurface>,
}

#[derive(Clone)]
struct EdgeData {
    index: usize,
    points: Vec<Vec3>,
    mid: Vec3,
    length: f64,
    circle: Option<EdgeCircle>,
    curve_kind: String,
}

struct TopologyData {
    tolerance_mm: f64,
    faces: Vec<FaceData>,
    edges: Vec<EdgeData>,
    edge_faces: Vec<Vec<u32>>,
}

fn polyline_mid(points: &[Vec3]) -> (Vec3, f64) {
    if points.is_empty() {
        return (Vec3::ZERO, 0.0);
    }
    let total: f64 = points
        .windows(2)
        .map(|pair| (pair[1] - pair[0]).len())
        .sum();
    if total <= 1e-12 {
        return (points[0], 0.0);
    }
    let mut remaining = total * 0.5;
    let mut previous = points[0];
    for point in &points[1..] {
        let segment = (*point - previous).len();
        if segment > 0.0 && remaining <= segment {
            let ratio = remaining / segment;
            return (previous + (*point - previous) * ratio, total);
        }
        remaining -= segment;
        previous = *point;
    }
    (*points.last().expect("non-empty polyline"), total)
}

impl TopologyData {
    fn from_body(
        body: &Body,
        tolerance_mm: f64,
        include_circles: bool,
    ) -> Result<Self, solidcraft_kernel::KernelError> {
        let mesh = body.tessellate(tolerance_mm)?;
        let face_count = body.face_count();
        let mut areas = vec![0.0_f64; face_count];
        let mut centroids = vec![Vec3::ZERO; face_count];
        let mut normals = vec![Vec3::ZERO; face_count];
        let mut normal_sums = vec![Vec3::ZERO; face_count];
        let mut radial_sums = vec![0.0_f64; face_count];
        let mut radial_areas = vec![0.0_f64; face_count];
        let mut planar = vec![true; face_count];
        let surfaces: Vec<Option<FaceSurface>> = (0..face_count)
            .map(|index| face_surface(body, index))
            .collect();
        for (triangle, face_index) in mesh.triangles.iter().zip(&mesh.tri_face) {
            let index = *face_index as usize;
            if index >= face_count {
                continue;
            }
            let a = mesh.positions[triangle[0] as usize];
            let b = mesh.positions[triangle[1] as usize];
            let c = mesh.positions[triangle[2] as usize];
            let cross = (b - a).cross(c - a);
            let area = cross.len() * 0.5;
            if area <= 0.0 {
                continue;
            }
            areas[index] += area;
            let triangle_centroid = (a + b + c) * (1.0 / 3.0);
            centroids[index] += triangle_centroid * area;
            if let Some(normal) = cross.normalized() {
                normal_sums[index] += normal * area;
                if let Some(FaceSurface::Cylinder { origin, axis, .. }) = surfaces[index] {
                    let axis = axis.vec();
                    let delta = triangle_centroid - origin;
                    let radial = delta - axis * delta.dot(axis);
                    if let Some(radial) = radial.normalized() {
                        radial_sums[index] += normal.dot(radial) * area;
                        radial_areas[index] += area;
                    }
                }
                if normals[index] == Vec3::ZERO {
                    normals[index] = normal;
                } else if normals[index].dot(normal) < 1.0 - 1e-6 {
                    planar[index] = false;
                }
            }
        }
        let faces = (0..face_count)
            .map(|index| FaceData {
                index,
                area: areas[index],
                centroid: if areas[index] > 0.0 {
                    centroids[index] / areas[index]
                } else {
                    Vec3::ZERO
                },
                plane_normal: if planar[index] && normals[index] != Vec3::ZERO {
                    normals[index].normalized()
                } else {
                    None
                },
                normal: normal_sums[index].normalized(),
                radial_dot: if radial_areas[index] > 0.0 {
                    Some(radial_sums[index] / radial_areas[index])
                } else {
                    None
                },
                surface: surfaces[index],
            })
            .collect();
        let line_tol = (body.size() * 1e-6).max(1e-6);
        let circles = if include_circles {
            edge_circles(body)
        } else {
            Vec::new()
        };
        let edges = mesh
            .edges
            .iter()
            .enumerate()
            .map(|(index, points)| {
                let (mid, length) = polyline_mid(points);
                let circle = circles.get(index).copied().flatten();
                let curve_kind = if circle.is_some() {
                    "circle".to_string()
                } else if !include_circles && points.len() <= 2 {
                    "unknown".to_string()
                } else if polyline_is_line(points, line_tol) {
                    "line".to_string()
                } else {
                    "freeform".to_string()
                };
                EdgeData {
                    index,
                    points: points.clone(),
                    mid,
                    length,
                    circle,
                    curve_kind,
                }
            })
            .collect();
        Ok(Self {
            tolerance_mm,
            faces,
            edges,
            edge_faces: mesh.edge_faces,
        })
    }
}

/// Full topology snapshot: faces, edges and face-edge adjacency from one tessellation.
#[pyclass(module = "antcam_solidcraft")]
pub struct TopologyPy {
    tolerance_mm: f64,
    faces: Vec<Py<FaceInfoPy>>,
    edges: Vec<Py<EdgeInfoPy>>,
    edge_faces: Vec<Vec<u32>>,
}

impl TopologyPy {
    fn from_data(py: Python<'_>, data: &TopologyData) -> PyResult<Self> {
        let mut faces = Vec::with_capacity(data.faces.len());
        for face in &data.faces {
            let surface = face
                .surface
                .map(|surface| face_surface_dict(py, surface))
                .transpose()?;
            faces.push(Py::new(
                py,
                FaceInfoPy {
                    index: face.index,
                    area: face.area,
                    centroid: (face.centroid.x, face.centroid.y, face.centroid.z),
                    plane_normal: face
                        .plane_normal
                        .map(|normal| (normal.x, normal.y, normal.z)),
                    normal: face.normal.map(|normal| (normal.x, normal.y, normal.z)),
                    radial_dot: face.radial_dot,
                    surface,
                },
            )?);
        }
        let mut edges = Vec::with_capacity(data.edges.len());
        for edge in &data.edges {
            let points = points_array(py, &edge.points)?;
            let circle = edge
                .circle
                .map(|circle| edge_circle_dict(py, circle))
                .transpose()?;
            edges.push(Py::new(
                py,
                EdgeInfoPy {
                    index: edge.index,
                    mid: (edge.mid.x, edge.mid.y, edge.mid.z),
                    length: edge.length,
                    curve_kind: edge.curve_kind.clone(),
                    points,
                    circle,
                },
            )?);
        }
        Ok(Self {
            tolerance_mm: data.tolerance_mm,
            faces,
            edges,
            edge_faces: data.edge_faces.clone(),
        })
    }
}

#[pymethods]
impl TopologyPy {
    #[getter]
    fn tolerance_mm(&self) -> f64 {
        self.tolerance_mm
    }

    #[getter]
    fn faces(&self, py: Python<'_>) -> Vec<Py<FaceInfoPy>> {
        self.faces.iter().map(|face| face.clone_ref(py)).collect()
    }

    #[getter]
    fn edges(&self, py: Python<'_>) -> Vec<Py<EdgeInfoPy>> {
        self.edges.iter().map(|edge| edge.clone_ref(py)).collect()
    }

    #[getter]
    fn edge_faces(&self) -> Vec<Vec<u32>> {
        self.edge_faces.clone()
    }

    fn face_edges(&self, face_index: u32) -> Vec<usize> {
        self.edge_faces
            .iter()
            .enumerate()
            .filter(|(_, faces)| faces.contains(&face_index))
            .map(|(index, _)| index)
            .collect()
    }

    fn edge_faces_of(&self, edge_index: usize) -> Vec<u32> {
        self.edge_faces.get(edge_index).cloned().unwrap_or_default()
    }

    fn __repr__(&self) -> String {
        format!(
            "Topology(faces={}, edges={}, tolerance={:.4} mm)",
            self.faces.len(),
            self.edges.len(),
            self.tolerance_mm
        )
    }
}

/// One B-rep body read from a STEP file.
///
/// The body keeps the kernel B-rep in Rust; Python only sees metadata, meshes
/// and queries.
#[pyclass(module = "antcam_solidcraft")]
pub struct BodyPy {
    inner: Body,
    name: String,
    path: Vec<String>,
    instance: Option<String>,
    color: Option<(f32, f32, f32)>,
    closed: bool,
    file_faces: usize,
    source_item: u64,
    topology_cache: Mutex<Option<(u64, bool, Arc<TopologyData>)>>,
}

impl BodyPy {
    fn from_imported(imported: ImportedBody) -> Self {
        let color = imported.color.map(|c| (c[0], c[1], c[2]));
        Self {
            inner: imported.body,
            name: imported.name,
            path: imported.path,
            instance: imported.instance,
            color,
            closed: imported.closed,
            file_faces: imported.file_faces,
            source_item: imported.source_item,
            topology_cache: Mutex::new(None),
        }
    }

    fn clone_body(&self) -> Body {
        self.inner.clone()
    }
}

#[pymethods]
impl BodyPy {
    #[getter]
    fn name(&self) -> &str {
        &self.name
    }

    #[getter]
    fn path(&self) -> Vec<String> {
        self.path.clone()
    }

    #[getter]
    fn instance(&self) -> Option<String> {
        self.instance.clone()
    }

    #[getter]
    fn color(&self) -> Option<(f32, f32, f32)> {
        self.color
    }

    #[getter]
    fn closed(&self) -> bool {
        self.closed
    }

    #[getter]
    fn file_faces(&self) -> usize {
        self.file_faces
    }

    #[getter]
    fn source_item(&self) -> u64 {
        self.source_item
    }

    #[getter]
    fn face_count(&self) -> usize {
        self.inner.face_count()
    }

    #[getter]
    fn edge_count(&self) -> usize {
        self.inner.edge_count()
    }

    #[getter]
    fn vertex_count(&self) -> usize {
        self.inner.vertex_count()
    }

    #[getter]
    fn bbox_min(&self) -> (f64, f64, f64) {
        let b = self.inner.outline_bounds();
        (b.min.x, b.min.y, b.min.z)
    }

    #[getter]
    fn bbox_max(&self) -> (f64, f64, f64) {
        let b = self.inner.outline_bounds();
        (b.max.x, b.max.y, b.max.z)
    }

    #[pyo3(signature = (tolerance_mm=None))]
    fn volume(&self, py: Python<'_>, tolerance_mm: Option<f64>) -> Option<f64> {
        let body = self.clone_body();
        let tol = tolerance_mm.unwrap_or_else(|| (body.size() * 1e-3).max(1e-4));
        py.detach(move || body.volume_at(tol))
    }

    #[pyo3(signature = (tolerance_mm=0.03, angle_deg=2.0))]
    fn mesh(&self, py: Python<'_>, tolerance_mm: f64, angle_deg: f64) -> PyResult<MeshPy> {
        if tolerance_mm <= 0.0 {
            return Err(PyValueError::new_err("tolerance_mm must be positive"));
        }
        if !(0.0 < angle_deg && angle_deg < 180.0) {
            return Err(PyValueError::new_err("angle_deg must be in (0, 180)"));
        }
        let body = self.clone_body();
        let angle = angle_deg.to_radians();
        let mesh = py
            .detach(move || body.display_mesh_angular(tolerance_mm, angle))
            .map_err(kernel_err)?;
        MeshPy::from_mesh(py, mesh)
    }

    #[pyo3(signature = (tolerance_mm=None, include_circles=true))]
    fn topology(
        &self,
        py: Python<'_>,
        tolerance_mm: Option<f64>,
        include_circles: bool,
    ) -> PyResult<Py<TopologyPy>> {
        let tolerance =
            tolerance_mm.unwrap_or_else(|| (self.inner.size() * 1e-3).max(MIN_FACE_TOL_MM));
        let key = tolerance.to_bits();
        if let Ok(cache) = self.topology_cache.lock()
            && let Some((cached_tolerance, cached_circles, data)) = cache.as_ref()
            && *cached_tolerance == key
            && *cached_circles == include_circles
        {
            return Py::new(py, TopologyPy::from_data(py, data)?);
        }
        let body = self.clone_body();
        let data = Arc::new(
            py.detach(move || TopologyData::from_body(&body, tolerance, include_circles))
                .map_err(kernel_err)?,
        );
        if let Ok(mut cache) = self.topology_cache.lock() {
            *cache = Some((key, include_circles, data.clone()));
        }
        Py::new(py, TopologyPy::from_data(py, &data)?)
    }

    #[pyo3(signature = (tolerance_mm=None))]
    fn faces(&self, py: Python<'_>, tolerance_mm: Option<f64>) -> PyResult<Vec<FaceInfoPy>> {
        let tolerance =
            tolerance_mm.unwrap_or_else(|| (self.inner.size() * 1e-3).max(MIN_FACE_TOL_MM));
        let body = self.clone_body();
        let surface_body = body.clone();
        let faces = py
            .detach(move || body.faces(tolerance))
            .map_err(kernel_err)?;
        let surfaces: Vec<Option<FaceSurface>> = py.detach(|| {
            faces
                .iter()
                .map(|face| face_surface(&surface_body, face.index))
                .collect()
        });
        faces
            .into_iter()
            .zip(surfaces)
            .map(|(face, surface)| {
                let surface = surface
                    .map(|surface| face_surface_dict(py, surface))
                    .transpose()?;
                Ok(FaceInfoPy {
                    index: face.index,
                    area: face.area,
                    centroid: (face.centroid.x, face.centroid.y, face.centroid.z),
                    plane_normal: face.plane_normal.map(|n| (n.x, n.y, n.z)),
                    normal: None,
                    radial_dot: None,
                    surface,
                })
            })
            .collect()
    }

    #[pyo3(signature = (tolerance_mm=None, include_circles=true))]
    fn edges(
        &self,
        py: Python<'_>,
        tolerance_mm: Option<f64>,
        include_circles: bool,
    ) -> PyResult<Vec<EdgeInfoPy>> {
        let tolerance =
            tolerance_mm.unwrap_or_else(|| (self.inner.size() * 1e-3).max(MIN_FACE_TOL_MM));
        let body = self.clone_body();
        let circle_body = body.clone();
        let edges = py
            .detach(move || body.edges(tolerance))
            .map_err(kernel_err)?;
        let circles: Vec<Option<EdgeCircle>> = if include_circles {
            py.detach(|| edge_circles(&circle_body))
        } else {
            vec![None; edges.len()]
        };
        let line_tol = (self.inner.size() * 1e-6).max(1e-6);
        edges
            .into_iter()
            .enumerate()
            .map(|(index, edge)| {
                let circle = circles.get(index).copied().flatten();
                let points = points_array(py, &edge.points)?;
                let has_circle = circle.is_some();
                let curve_kind = if has_circle {
                    "circle".to_string()
                } else if !include_circles && edge.points.len() <= 2 {
                    // Without circle fitting a two-point edge could be a tiny arc or a line.
                    "unknown".to_string()
                } else if polyline_is_line(&edge.points, line_tol) {
                    "line".to_string()
                } else {
                    "freeform".to_string()
                };
                let circle = circle
                    .map(|circle| edge_circle_dict(py, circle))
                    .transpose()?;
                Ok(EdgeInfoPy {
                    index: edge.index,
                    mid: (edge.mid.x, edge.mid.y, edge.mid.z),
                    length: edge.length,
                    curve_kind,
                    points,
                    circle,
                })
            })
            .collect()
    }

    #[pyo3(signature = (point, tolerance_mm=None))]
    fn nearest_edge(
        &self,
        py: Python<'_>,
        point: (f64, f64, f64),
        tolerance_mm: Option<f64>,
    ) -> PyResult<Option<(usize, f64)>> {
        let tolerance =
            tolerance_mm.unwrap_or_else(|| (self.inner.size() * 1e-3).max(MIN_FACE_TOL_MM));
        let body = self.clone_body();
        let p = Vec3::new(point.0, point.1, point.2);
        py.detach(move || body.nearest_edge(p, tolerance))
            .map_err(kernel_err)
    }

    fn contains(&self, py: Python<'_>, point: (f64, f64, f64)) -> bool {
        let body = self.clone_body();
        let p = Vec3::new(point.0, point.1, point.2);
        py.detach(move || body.contains(p))
    }

    fn validity(&self, py: Python<'_>) -> Vec<String> {
        let body = self.clone_body();
        py.detach(move || body.validity())
    }

    fn __repr__(&self) -> String {
        format!(
            "Body(name={:?}, faces={}, edges={}, closed={})",
            self.name,
            self.inner.face_count(),
            self.inner.edge_count(),
            self.closed
        )
    }
}

/// A STEP document: the imported B-rep bodies plus file metadata.
#[pyclass(module = "antcam_solidcraft")]
pub struct StepDocument {
    inner: Arc<StepImport>,
}

impl StepDocument {
    fn from_import(import: StepImport) -> Self {
        Self {
            inner: Arc::new(import),
        }
    }
}

#[pymethods]
impl StepDocument {
    #[staticmethod]
    #[pyo3(signature = (data, file_name="part.step"))]
    fn from_bytes(py: Python<'_>, data: &[u8], file_name: &str) -> PyResult<Self> {
        let text = step_text(data)?;
        let import = py
            .detach(move || solidcraft_kernel::step_import(&text))
            .map_err(|err| PyRuntimeError::new_err(format!("{file_name}: {err}")))?;
        Ok(Self::from_import(import))
    }

    #[staticmethod]
    fn from_path(py: Python<'_>, path: &str) -> PyResult<Self> {
        let data = std::fs::read(path).map_err(io_err)?;
        Self::from_bytes(py, &data, path)
    }

    #[getter]
    fn body_count(&self) -> usize {
        self.inner.bodies.len()
    }

    #[getter]
    fn schema(&self) -> String {
        self.inner.schema.clone()
    }

    #[getter]
    fn system(&self) -> String {
        self.inner.system.clone()
    }

    #[getter]
    fn preprocessor(&self) -> String {
        self.inner.preprocessor.clone()
    }

    #[getter]
    fn description(&self) -> String {
        self.inner.description.clone()
    }

    #[getter]
    fn warnings(&self) -> Vec<String> {
        self.inner.warnings.clone()
    }

    fn bodies(&self) -> Vec<BodyPy> {
        self.inner
            .bodies
            .iter()
            .cloned()
            .map(BodyPy::from_imported)
            .collect()
    }

    fn body(&self, index: usize) -> PyResult<BodyPy> {
        self.inner
            .bodies
            .get(index)
            .cloned()
            .map(BodyPy::from_imported)
            .ok_or_else(|| PyValueError::new_err(format!("body index out of range: {index}")))
    }

    fn __repr__(&self) -> String {
        format!(
            "StepDocument(bodies={}, schema={:?}, system={:?})",
            self.inner.bodies.len(),
            self.inner.schema,
            self.inner.system
        )
    }
}

/// Incremental STEP reader: call `step()` until it returns False, then `finish()`.
///
/// This keeps a UI responsive on large files without a Python callback inside
/// the Rust worker.
#[pyclass(module = "antcam_solidcraft")]
pub struct StepDocumentReader {
    inner: Option<StepReading>,
}

#[pymethods]
impl StepDocumentReader {
    #[staticmethod]
    fn from_bytes(py: Python<'_>, data: &[u8]) -> PyResult<Self> {
        let text = step_text(data)?;
        let reading = py
            .detach(move || StepReading::new(&text))
            .map_err(kernel_err)?;
        Ok(Self {
            inner: Some(reading),
        })
    }

    #[staticmethod]
    fn from_path(py: Python<'_>, path: &str) -> PyResult<Self> {
        let data = std::fs::read(path).map_err(io_err)?;
        Self::from_bytes(py, &data)
    }

    fn step(&mut self, py: Python<'_>) -> PyResult<bool> {
        let inner = self
            .inner
            .as_mut()
            .ok_or_else(|| PyRuntimeError::new_err("reader already finished"))?;
        Ok(py.detach(|| inner.step()))
    }

    fn progress(&self) -> PyResult<(usize, usize)> {
        let inner = self
            .inner
            .as_ref()
            .ok_or_else(|| PyRuntimeError::new_err("reader already finished"))?;
        Ok(inner.progress())
    }

    fn finish(&mut self, py: Python<'_>) -> PyResult<StepDocument> {
        let inner = self
            .inner
            .take()
            .ok_or_else(|| PyRuntimeError::new_err("reader already finished"))?;
        let import = py.detach(move || inner.finish()).map_err(kernel_err)?;
        Ok(StepDocument::from_import(import))
    }

    fn __repr__(&self) -> String {
        match &self.inner {
            Some(reader) => {
                let (done, total) = reader.progress();
                format!("StepDocumentReader(done={done}, total={total})")
            }
            None => "StepDocumentReader(finished)".to_string(),
        }
    }
}

#[pymodule]
fn antcam_solidcraft(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<StepDocument>()?;
    m.add_class::<StepDocumentReader>()?;
    m.add_class::<BodyPy>()?;
    m.add_class::<MeshPy>()?;
    m.add_class::<FaceInfoPy>()?;
    m.add_class::<EdgeInfoPy>()?;
    m.add_class::<TopologyPy>()?;
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;
    Ok(())
}
