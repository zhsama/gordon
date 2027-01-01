# London routing inputs

The two compressed graphs and their route metadata in this directory contain
data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright).
These derived databases are available under the
[Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
This data notice applies only to the graph and route files.

These are the inputs used in the [London benchmark](../README.md) at
`8b97340`. [prepare_data.py](../prepare_data.py) queries the Overpass API for
Central London roads, builds a directed graph in compressed sparse row (CSR)
format, then contracts degree-two chains while preserving the route endpoints.
The JSON files give the route endpoints, distances in decimetres, settled
counts and path lengths for each graph. Rerunning the query against live map
data can change the graph and the expected routes.

The performance check decompresses the XZ files with Python's `lzma` module in
a temporary directory. To use these inputs with `run.py`, copy the JSON files
and decompress both graphs into a writable directory, then pass that directory
to `--data-dir`. Video rendering requires the additional geometry and basemaps
from `prepare_data.py`.
