"""Helper module for NEMO data."""

import warnings

import iris
import numpy as np
from iris.analysis import WeightedAggregator
from iris.coords import CellMeasure
from iris.exceptions import CoordinateNotFoundError

_nemo_horizontal_coords = (
    "latitude",
    "longitude",
)

_nemo_vertical_coords = (
    "deptht",
    "Vertical T levels",
    "depthu",
    "Vertical U levels",
    "depthv",
    "Vertical V levels",
)


def _yield_coords(cube, names):
    for c in cube.coords():
        if c.name() in names:
            yield c


def area_coords(cube):
    return _yield_coords(cube, _nemo_horizontal_coords)


def spatial_coords(cube):
    return _yield_coords(cube, (*_nemo_horizontal_coords, *_nemo_vertical_coords))


def depth_coords(cube):
    return _yield_coords(cube, _nemo_vertical_coords)


def depth_coord(cube):
    coords = tuple(depth_coords(cube))
    if len(coords) != 1:
        raise CoordinateNotFoundError(
            "More than one depth coordinate found in NEMO data"
            if len(coords)
            else "No depth coordinate found in NEMO data"
        )
    coord = coords[0]
    if not coord.standard_name:
        coord.standard_name = "depth"
    return coord


def has_depth(cube):
    return len(tuple(depth_coords(cube))) > 0


def _add_cell_size(cube, domain_file, grid):
    """Compute cell weights for spatial averaging in 2d and 3d"""
    domain = iris.load(domain_file)
    e1, e2 = (  # NEMO grid scale factors in horizontal directions
        domain.extract(f"e1{grid.lower()}")[0][0],
        domain.extract(f"e2{grid.lower()}")[0][0],
    )
    is_3d = has_depth(cube)
    if is_3d:
        e3 = domain.extract(f"e3{grid.lower()}_0")[0][0]
    weights = e1 * e2 * e3 if is_3d else e1 * e2
    weights = np.broadcast_to(weights.data, cube.shape)
    if is_3d:
        cell_size = CellMeasure(
            weights, var_name="cell_size", units="m3", measure="volume"
        )
    else:
        cell_size = CellMeasure(
            weights, var_name="cell_size", units="m2", measure="area"
        )
    dims = tuple(range(len(weights.shape)))
    cube.add_cell_measure(cell_size, dims)


def remove_unique_attributes(cube):
    drop = ("uuid", "timeStamp")  # these are unique for each NEMO file
    for attribute in drop:
        cube.attributes.pop(attribute, None)
    return cube


def compute_global_aggregate(cube, domain, grid, operation: WeightedAggregator):
    _add_cell_size(cube, domain, grid)
    with warnings.catch_warnings():
        # Suppress warning about insufficient metadata.
        warnings.filterwarnings(
            "ignore",
            "Collapsing a multi-dimensional coordinate.",
            UserWarning,
        )
        global_aggregate = cube.collapsed(
            spatial_coords(cube),
            operation,
            weights="cell_size",
        )
    return global_aggregate

def compute_moc_timeseries(cube, moc_lat, nbasin, operation):
    """
    Compute MOC timeseries from diaptr3d output from NEMO
    """
    # we need to access basin coordinate by its var_name, not long_name
    basin_coord = cube.coord(var_name="basin")
    basin_dim = cube.coord_dims(basin_coord)[0]
    # default to basin=1 (global) if nbasin exceeds basin coord max
    # If NEMO is run without the subbasins.nc file, there will only be 
    # one basin. Global works for AMOC in a pinch. 
    if nbasin > basin_coord.points.max(): 
        print(f"Warning: basin index %d exceeds basin coordinate bounds. Using nbasin=1 (global)" % (nbasin,))
        nbasin = 1
    basin_idx = int(np.where(basin_coord.points == nbasin)[0][0])
    idx = [slice(None)] * cube.ndim
    idx[basin_dim] = basin_idx
    cube = cube[tuple(idx)]
    # find j point nearest to the chosen latitude
    lat_coord = cube.coord("latitude")
    lat_dim = cube.coord_dims(lat_coord)[0]
    lat_idx = int(np.abs(lat_coord.points[:,0] - moc_lat).argmin())
    idx = [slice(None)] * cube.ndim
    idx[lat_dim] = lat_idx
    cube_lat = cube[tuple(idx)]
    # operation along depth at that latitude -> time series 
    depth_coord = cube.coord(var_name="depthw")
    moc = cube_lat.collapsed(depth_coord, operation)
    # remove the len-1 x dimension
    moc = iris.util.squeeze(moc)
    return moc
