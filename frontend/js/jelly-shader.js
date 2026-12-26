// jelly-shader.js - Mochi himself, in real 3D (GLSL). No model file: his shape is a formula.
//
// JELLY_BODY describes him: a soft round mochi with a sprout, headphones and glasses that can appear,
// and a face painted on. The same body is used on the pages (JELLY_SHADER) and on the big Stage (stage.js).
//
// Units: he is about 1.8 wide and 1 high and stands on y = 0. jelly.js moves him by changing the uniforms.

const JELLY_BODY = `
uniform vec3 uPull, uGrab;        // where he is grabbed, and how far that spot is pulled
uniform vec4 uPose;               // turn (left/right), tilt (roll), lean (jelly bend), squash (1 = normal)
uniform vec4 uFace;               // look x, look y, eyes open, mouth open
uniform vec4 uMood;               // happy, sleepy, blush, glasses
uniform vec4 uExtra;              // headphones, sprout sway, inner glow, pixel size
uniform vec3 uTint, uAccent, uKey, uKeyCol, uSkyCol, uGroundCol;

mat2 rot(float a) { float c = cos(a), s = sin(a); return mat2(c, -s, s, c); }
float smin(float a, float b, float k) { float h = max(k - abs(a - b), 0.0) / k; return min(a, b) - h * h * k * 0.25; }
float ellipsoid(vec3 p, vec3 r) { float a = length(p / r), b = length(p / (r * r)); return a * (a - 1.0) / max(b, 0.0001); }
float ring(vec3 p, float R, float r) { return length(vec2(length(p.xy) - R, p.z)) - r; }
float capsule(vec3 p, vec3 a, vec3 b, float r) { vec3 q = p - a, d = b - a; return length(q - d * clamp(dot(q, d) / dot(d, d), 0.0, 1.0)) - r; }

// From the world into his own, undeformed body
vec3 inside(vec3 p) {
  vec3 g = p - uGrab - uPull * 0.55;
  p -= uPull * exp(-dot(g, g) * 1.9) * smoothstep(-0.05, 0.45, p.y);          // pulled like chewing gum
  p.xy = rot(uPose.y) * p.xy;
  p.x -= uPose.z * p.y * p.y * 0.55;
  p.y /= uPose.w;
  p.xz *= sqrt(uPose.w);                                                      // flatter = wider: jelly keeps its volume
  p.xz = rot(uPose.x) * p.xz;
  return p;
}

// Distance to him, and what we hit: 0 skin, 1 leaf, 2 headphones, 3 ear pads, 4 glasses
vec2 mochi(vec3 p) {
  vec3 q = inside(p);
  float d = smin(ellipsoid(q - vec3(0.0, 0.55, 0.0), vec3(0.80, 0.62, 0.74)), ellipsoid(q - vec3(0.0, 0.33, 0.0), vec3(0.92, 0.42, 0.84)), 0.30);
  d = -smin(-d, q.y + 0.005, 0.10);                                           // flat where he sits, with a round rim
  vec2 r = vec2(d, 0.0);

  vec3 s = q - vec3(0.0, 1.15, 0.0);                                          // the sprout: stalk and two leaves
  if (dot(s, s) < 0.35) {
    s.x -= uExtra.y * s.y;
    float stalk = capsule(s, vec3(0.0, -0.05, 0.0), vec3(0.0, 0.10, 0.0), 0.020);
    vec3 a = s - vec3(0.0, 0.10, 0.0);
    a.x = abs(a.x) - 0.135; a.y -= 0.055;
    a.xy = rot(0.50 + uExtra.y * 0.4 * sign(s.x)) * a.xy;
    float leaf = ellipsoid(a, vec3(0.160, 0.040, 0.090));
    float e = smin(stalk, leaf, 0.03);
    if (e < r.x) r = vec2(e, 1.0);
  }
  if (uExtra.x > 0.02) {                                                      // headphones grow out of nothing
    vec3 h = q - vec3(0.0, 0.52, 0.0);
    float k = uExtra.x, band = max(ring(h, 0.79 + 0.03 * k, 0.055 * k), 0.05 - h.y);
    vec3 c = vec3(abs(h.x) - 0.84, h.y - 0.02, h.z);
    float pad = ellipsoid(c + vec3(0.03, 0.0, 0.0), vec3(0.10, 0.235, 0.215) * k), cup = ellipsoid(c - vec3(0.035, 0.0, 0.0), vec3(0.10, 0.195, 0.18) * k);
    if (min(band, cup) < r.x) r = vec2(min(band, cup), 2.0);
    if (pad < r.x) r = vec2(pad, 3.0);
  }
  if (uMood.w > 0.02) {                                                       // little round glasses
    vec3 g = q - vec3(0.0, 0.52, 0.85);
    float z = g.z + 0.50 * g.x * g.x + 0.47 * g.y;                             // they follow the curve of his face
    float e = min(ring(vec3(abs(g.x) - 0.280, g.y, z), 0.178, 0.019 * uMood.w), capsule(vec3(abs(g.x), g.y, z), vec3(0.0, 0.02, 0.01), vec3(0.105, 0.01, 0.0), 0.016 * uMood.w));
    if (e < r.x) r = vec2(e, 4.0);
  }
  return r;
}

// Which way his surface faces at p (xyz), and how far it is from him to the spot q (w)
vec4 slope(vec3 p, vec3 q) {
  vec4 n = vec4(0.0);
  for (int i = int(min(uExtra.w, 0.0)); i < 5; i++) {        // a start the compiler can't know: it keeps one copy of mochi() instead of five
    vec3 e = 0.5773 * (2.0 * vec3(float(((i + 3) >> 1) & 1), float((i >> 1) & 1), float(i & 1)) - 1.0);
    float d = mochi(i == 4 ? q : p + e * 0.0025).x;
    if (i == 4) n.w = d; else n.xyz += e * d;
  }
  return vec4(normalize(n.xyz), n.w);
}

// Rosy cheeks. q = the spot in his own body
vec3 cheeks(vec3 q, vec3 col) {
  vec2 f = vec2(abs(q.x - uFace.x * 0.075) - 0.500, q.y - 0.385 - uFace.y * 0.055) / vec2(0.125, 0.078);
  return q.z < 0.0 ? col : mix(col, vec3(1.0, 0.42, 0.54), exp(-dot(f, f) * 1.1) * (0.55 + 0.40 * uMood.z));
}

// Eyes and mouth, painted over everything else so no shine ever washes them out
vec3 face(vec3 q, vec3 col) {
  if (q.z < 0.0) return col;
  float aa = uExtra.w * 1.2;
  vec2 f = vec2(q.x, q.y - 0.52) - uFace.xy * vec2(0.075, 0.055);
  vec3 ink = vec3(0.15, 0.08, 0.18) + col * 0.05;
  float side = f.x < 0.0 ? -1.0 : 1.0;

  vec2 e = vec2(f.x - side * 0.280, f.y);
  float open = uFace.z * (1.0 - uMood.x) * (1.0 - uMood.y), tall = max(open, 0.12);
  float eye = (length(e / vec2(0.094, 0.122 * tall)) - 1.0) * 0.09 * tall;
  col = mix(col, ink, smoothstep(aa, -aa, eye) * smoothstep(0.05, 0.20, open));
  if (open > 0.35) {
    vec2 g = e - uFace.xy * vec2(0.020, 0.018);
    float glint = smoothstep(aa, -aa, length(g - vec2(-0.026, 0.044)) - 0.034) + smoothstep(aa, -aa, length(g - vec2(0.030, -0.044)) - 0.017) * 0.8;
    col = mix(col, vec3(1.0), min(glint, 1.0));
    col += vec3(0.30, 0.22, 0.42) * smoothstep(aa, -aa, eye + 0.012) * smoothstep(0.02, -0.10, e.y) * (1.0 - min(glint, 1.0));     // light in the dark of his eyes
  }
  float up = max(abs(length(e + vec2(0.0, 0.040)) - 0.088) - 0.021, -(e.y + 0.012));            // happy: ^ ^
  float down = max(abs(length(e - vec2(0.0, 0.045)) - 0.088) - 0.019, e.y - 0.004);             // asleep, or a blink: closed
  col = mix(col, ink, smoothstep(aa, -aa, up) * smoothstep(0.4, 0.8, uMood.x));
  col = mix(col, ink, smoothstep(aa, -aa, down) * max(smoothstep(0.5, 0.9, uMood.y), (1.0 - smoothstep(0.05, 0.20, open)) * (1.0 - smoothstep(0.4, 0.8, uMood.x))));

  vec2 m = f + vec2(0.0, 0.140);                                                                // a tiny smile, or an open mouth
  float o = uFace.w, smile = max(abs(length(m - vec2(0.0, 0.030)) - 0.060) - 0.016, m.y - 0.012);
  col = mix(col, ink, smoothstep(aa, -aa, smile) * (1.0 - smoothstep(0.1, 0.35, o)));
  float hole = (length((m + vec2(0.0, 0.020 * o)) / vec2(0.080 - 0.012 * o, 0.022 + 0.090 * o)) - 1.0) * 0.055;
  vec3 inner = mix(vec3(0.42, 0.09, 0.19), vec3(1.0, 0.50, 0.56), smoothstep(-0.02, -0.08 * o - 0.01, m.y));
  return mix(col, inner, smoothstep(aa, -aa, hole) * smoothstep(0.12, 0.35, o));
}

// Light on him. p = the spot, v = where we look, mat = what it is
vec3 shade(vec3 p, vec3 v, float mat) {
  vec4 s = slope(p, p + v * 0.34);
  vec3 n = s.xyz, l = normalize(uKey), q = inside(p);
  float wrap = pow(dot(n, l) * 0.5 + 0.5, 1.4), rim = pow(1.0 - max(dot(n, -v), 0.0), 3.0);
  float up = n.y * 0.5 + 0.5, ao = mix(0.62, 1.0, smoothstep(0.0, 0.42, p.y));
  float shine = pow(max(dot(n, normalize(l - v)), 0.0), 70.0);
  vec3 light = uKeyCol * wrap * 0.95 + mix(uGroundCol, uSkyCol, up) * 0.55;
  if (mat < 0.5) {
    vec3 skin = cheeks(q, mix(vec3(1.0, 0.970, 0.975), uTint, 0.26 + 0.20 * (1.0 - smoothstep(0.0, 0.7, q.y))));
    float thin = smoothstep(-0.34, 0.0, s.w);                                 // thin edges let light through
    vec3 col = skin * light * ao;
    col += mix(uTint, uKeyCol, 0.4) * thin * 0.30 + uAccent * uExtra.z * (0.18 + 0.45 * rim);
    col += mix(uKeyCol, vec3(1.0), 0.4) * (shine * 0.40 + rim * 0.40 * (0.35 + wrap));
    vec2 h = rot(0.55) * vec2(q.x + 0.36, q.y - 0.93);                                          // the soft window of light on his head
    col += smoothstep(1.0, 0.45, length(h / vec2(0.20, 0.085))) * step(0.0, q.z) * 0.42;
    col += smoothstep(1.0, 0.35, length((q.xy - vec2(-0.600, 0.735)) / vec2(0.050, 0.050))) * step(0.0, q.z) * 0.36;
    return face(q, col);
  }
  vec3 base = mat < 1.5 ? mix(vec3(0.30, 0.66, 0.34), vec3(0.62, 0.90, 0.46), smoothstep(1.17, 1.42, q.y))
            : mat < 2.5 ? mix(uAccent, vec3(1.0), 0.10) : mat < 3.5 ? vec3(0.20, 0.17, 0.27) : vec3(0.24, 0.18, 0.30);
  return base * light * mix(ao, 1.0, 0.5) + mix(uKeyCol, vec3(1.0), 0.5) * (shine * 0.6 + rim * 0.25);
}
`;

const JELLY_SHADER = `#version 300 es
precision highp float;
uniform vec2 uRes;
uniform vec2 uShadow;             // how dark, how wide (he may be in the air)
${JELLY_BODY}
out vec4 frag;

void main() {
  // the camera looks a little down at him; the picture is 3.2 units high with (0, 0.85) in the middle
  vec2 s = (gl_FragCoord.xy / uRes - 0.5) * 3.2;
  const float D = 9.0, A = 0.15;
  vec3 f = vec3(0.0, -sin(A), -cos(A)), u = vec3(0.0, cos(A), -sin(A)), eye = vec3(0.0, 0.85, 0.0) - f * D;
  vec3 v = normalize(f * D + vec3(1.0, 0.0, 0.0) * s.x + u * s.y);
  float t = D - 2.0, near = 9.0, at = t, mat = 0.0;
  for (int i = 0; i < 56; i++) {
    vec2 d = mochi(eye + v * t);
    if (d.x < near) { near = d.x; at = t; mat = d.y; }
    if (d.x < 0.0012 || t > D + 1.8) break;
    t += d.x * 0.72;
  }
  float ground = -eye.y / v.y;                                         // his shadow on the ground
  vec3 g = eye + v * ground;
  vec2 k = g.xz / vec2(0.98, 0.80) / uShadow.y;
  float dark = uShadow.x * exp(-dot(k, k) * 1.7);
  vec4 col = vec4(vec3(0.05, 0.03, 0.10) * dark, dark);
  float a = 1.0 - smoothstep(0.0012, 0.0012 + uExtra.w * 1.2, near);   // smooth outline
  if (a > 0.0) {
    vec3 p = eye + v * at, c = shade(p, v, mat);
    c = c / (1.0 + max(max(c.r, max(c.g, c.b)) - 0.92, 0.0));          // never burnt out to plain white
    col = mix(col, vec4(c, 1.0), a);
  }
  frag = col;
}`;
