// One colour per approval step, shared by the Timeline cards and the billing chart markers.
export const TRAIL_COLORS = ['#0078d4', '#107c10', '#8764b8', '#ca5010', '#d13438', '#038387', '#5c2e91', '#986f0b', '#e3008c', '#69797e'];
export const trailColor = n => TRAIL_COLORS[(n - 1) % TRAIL_COLORS.length];
export const trailDay = d => (d ? new Date(`${d.slice(0, 10)}T00:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' }) : '');
