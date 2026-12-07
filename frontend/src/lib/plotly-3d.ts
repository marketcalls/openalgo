// Plotly 3D build — registers `surface`, `scatter3d`, and `mesh3d` (for /volsurface and 3D parameter sweeps).
import Plotly from 'plotly.js/lib/core'
import mesh3d from 'plotly.js/lib/mesh3d'
import scatter3d from 'plotly.js/lib/scatter3d'
import surface from 'plotly.js/lib/surface'

Plotly.register([surface, scatter3d, mesh3d])

export default Plotly
