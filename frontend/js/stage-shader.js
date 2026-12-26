// stage-shader.js - the Stage: Mochi's concert on your record (GLSL). stage.js feeds it.
//
// One picture = one pass: the hall with its lights, the spinning record with the album cover on it,
// Mochi (the same body as everywhere, from jelly-shader.js), his mirror image in the record, and a
// little audience of other mochis at the front.
//
// Units: the same as Mochi's. The record lies on y = 0 with its middle at (0, 0, 0); he stands on it.

const STAGE_SHADER = `#version 300 es
precision highp float;
uniform vec2 uRes;
uniform float uTime, uBass, uShow, uSpin, uLift, uWipe, uNewArt, uOldArt;   // uShow: 0 = lights out ... 1 = concert
uniform vec2 uHop;                // the audience jumps on the beat: one half, the other half
uniform vec3 uEye;                // the camera: turn, height angle, distance
uniform vec4 uBeam;               // where the four spotlights point
uniform float uBand[16];          // how loud 16 pitches are
uniform vec3 uPal[3];             // the cover's colours
uniform sampler2D uNew, uOld;     // the cover of this song and of the one before
${JELLY_BODY}
out vec4 frag;

const float R = 3.35, LABEL = 1.72, VIEW = 4.7;
float hash(float n) { return fract(sin(n * 91.345) * 47453.5453); }

// The album cover, at a spot -1..1. dx, dy: how far apart two pixels are there (bigger = softer)
vec3 cover(vec2 p, vec2 dx, vec2 dy) {
  vec2 q = vec2(p.x, -p.y) * 0.5 + 0.5, k = vec2(0.5, -0.5);
  float r = length(p);
  vec3 plain = mix(uPal[0], uPal[1], smoothstep(-0.9, 0.9, p.x + p.y)) * (0.78 + 0.22 * cos(r * 20.0));
  vec3 a = uNewArt > 0.5 ? textureGrad(uNew, q, dx * k, dy * k).rgb : plain, b = uOldArt > 0.5 ? textureGrad(uOld, q, dx * k, dy * k).rgb : plain;
  return mix(b, a, smoothstep(0.0, 0.18, uWipe * 1.75 - r));              // a new song opens from the middle
}

// The hall behind him: the cover as a soft wall of light, and four spotlights. p = a spot on that wall
vec3 hall(vec2 p) {
  vec3 wall = cover(vec2(p.x / 11.0, (p.y - 3.6) / 7.0), vec2(0.26, 0.0), vec2(0.0, 0.26));
  float fall = exp(-pow(abs(p.x) / 9.5, 2.0)) * smoothstep(-1.5, 2.5, p.y) * smoothstep(13.0, 3.0, p.y);
  vec3 col = vec3(0.012, 0.010, 0.022) + wall * wall * fall * (0.10 + 0.34 * uShow + 0.25 * uBass * uShow);
  for (int i = 0; i < 4; i++) {
    float x = float(i) * 4.4 - 6.6, a = uBeam[i];
    vec2 q = p - vec2(x, 10.6), d = vec2(sin(a), -cos(a));
    float along = dot(q, d), across = abs(q.x * d.y - q.y * d.x), wide = 0.10 + along * 0.105;
    if (along < 0.0) continue;
    float beam = exp(-pow(across / wide, 2.0) * 1.6) * 0.75 + exp(-pow(across / (wide * 0.35), 2.0)) * 0.35;
    vec3 c = mix(i == 0 || i == 3 ? uPal[0] : i == 1 ? uPal[1] : uPal[2], vec3(1.0), 0.18);
    col += c * beam * exp(-along * 0.13) * uShow * (0.42 + 0.75 * uBass);
  }
  return col;
}

// Loudness around the record, without steps
float loud(float a) {
  float x = abs(fract(a / 6.2832) * 2.0 - 1.0) * 14.0, f = fract(x);
  int i = int(x);
  f = f * f * (3.0 - 2.0 * f);
  return mix(uBand[i], uBand[i + 1], f);
}

// One row of the audience: round heads with sprouts, some with a light stick. Seen against the stage
vec3 crowd(vec2 p, vec3 col, float w, float base, float seed, float soft) {
  float n = floor(p.x / w);
  for (int j = int(min(uTime, 0.0)); j < 3; j++) {                         // the neighbours too: they may lean in here
    float k = float(j) - 1.0, id = n + k + seed, h = hash(id), hop = h < 0.5 ? uHop.x : uHop.y;
    vec2 c = vec2((n + k + 0.5 + (hash(id + 7.0) - 0.5) * 0.30) * w, base + (hash(id + 3.0) - 0.5) * 0.10 + hop * 0.13 * w * (0.6 + h));
    if (hash(id + 11.0) > 0.52 && uShow > 0.02) {
      float lean = sin(uTime * 2.6 + h * 2.0) * 0.30 + (h - 0.5) * 0.3;
      vec2 a = c + vec2((h - 0.5) * 0.4 * w, w * 0.50), b = a + vec2(sin(lean), cos(lean)) * w * 0.52, q = p - a, d = b - a;
      float s = length(q - d * clamp(dot(q, d) / dot(d, d), 0.25, 1.0));
      vec3 light = h < 0.33 ? uPal[0] : h < 0.66 ? uPal[1] : uPal[2];
      col += light * (exp(-s * 16.0 / w) * 0.55 + smoothstep(0.030 * w + soft, 0.030 * w - soft, s) * 0.9) * uShow * (0.6 + 0.6 * uBass);
    }
    vec2 q = (p - c) / w;
    float r = 0.50 + 0.05 * hash(id + 5.0), d = length(q / vec2(r, r * 0.80)) - 1.0;
    d = min(d, max(abs(q.x) - r + q.y * 0.45, q.y) / r);                   // his round belly goes on below
    vec2 l = vec2(abs(q.x) - 0.095, q.y - r * 0.80 - 0.085 - abs(q.x) * 0.35);       // two little leaves
    float leaf = min(length(l / vec2(0.105, 0.036)) - 1.0, max(abs(q.x) - 0.014, abs(q.y - r * 0.80 - 0.03) - 0.06) * 12.0);
    d = min(d * 0.45, leaf * 0.05);
    float edge = smoothstep(-0.16, 0.0, d) * smoothstep(-0.2, 0.5, q.y);
    vec3 body = vec3(0.016, 0.012, 0.028) + mix(uPal[1], uPal[0], h) * edge * (0.05 + 0.42 * uShow * (0.6 + uBass));
    col = mix(col, body, smoothstep(soft / w, -soft / w, d));
  }
  return col;
}

void main() {
  vec2 s = (gl_FragCoord.xy - uRes * 0.5) / uRes.y * VIEW;
  float px = VIEW / uRes.y, ct = cos(uEye.x), st = sin(uEye.x), ce = cos(uEye.y), se = sin(uEye.y);
  vec3 f = vec3(-st * ce, -se, -ct * ce), right = vec3(ct, 0.0, -st), up = cross(right, f);
  vec3 eye = vec3(0.0, 1.42, 0.0) - f * uEye.z, v = normalize(f * uEye.z + right * s.x + up * s.y);

  // ---- what lies under this pixel: the record, the floor, or the hall
  float plane = v.y < -0.001 ? -eye.y / v.y : 1e5;
  vec3 g = eye + v * plane;
  bool ground = plane < 40.0 && g.z > -14.0;
  vec3 o = ground ? g : eye, w = ground ? vec3(v.x, -v.y, v.z) : v;        // the way light goes on: straight, or mirrored
  float wall = (-14.0 - o.z) / w.z;
  vec3 col = hall((o + w * wall).xy);

  float c = cos(uSpin), n = sin(uSpin), r = length(g.xz), aa = clamp(fwidth(r), 0.001, 0.2);
  vec2 onArt = mat2(c, n, -n, c) * vec2(g.x, -g.z) / LABEL, dx = dFdx(onArt), dy = dFdy(onArt);
  if (ground) {
    float a = atan(g.z, g.x);
    vec3 mirror = col;
    // the floor: dark and polished. The music's light pours out from under the record
    float reach = 0.30 + 1.9 * loud(a - uTime * 0.12) + 1.5 * uBass;
    vec3 glow = mix(uPal[0], mix(uPal[1], uPal[2], 0.5 + 0.5 * sin(a * 2.0 - uTime * 0.4)), 0.5 + 0.5 * sin(a + uTime * 0.3));
    float outer = max(r - R, 0.0);
    col = mirror * mix(0.30, 1.0, smoothstep(3.0, 13.5, length(g.xz))) + glow * uShow * (exp(-outer / reach * 2.6) * 0.75 + exp(-outer * 9.0) * 0.65);

    // the record
    vec2 e = g.xz / max(r, 0.001);
    vec3 disc = vec3(0.010, 0.009, 0.014) + mirror * 0.20;
    float groove = sin(r * 210.0) * smoothstep(0.012, 0.003, aa), gap = smoothstep(0.018, 0.0, abs(fract(r * 2.3 + 0.2) - 0.5) / 2.3);
    disc *= 1.0 + groove * 0.22;
    for (int i = 0; i < 3; i++) {                                          // light on fine grooves becomes long narrow streaks
      vec3 l = normalize(vec3(i == 0 ? -4.0 : i == 1 ? 4.5 : 0.4, 5.0, i == 2 ? 4.0 : -3.5)), halfway = normalize(l - v);
      float along = dot(vec3(-e.y, 0.0, e.x), halfway), streak = pow(max(1.0 - along * along, 0.0), 55.0) * pow(max(halfway.y, 0.0), 6.0);
      disc += (i == 2 ? vec3(0.9) : mix(uPal[i], vec3(1.0), 0.35)) * streak * (0.16 + 1.15 * uShow + 0.5 * uBass * uShow) * (1.0 + groove * 0.35 - gap * 0.6);
    }
    vec3 art = cover(onArt, dx, dy);
    art = art * (0.26 + 0.62 * uShow + 0.20 * uBass * uShow) + mirror * 0.14;
    art *= 1.0 - 0.5 * smoothstep(0.03, 0.0, abs(r - LABEL * 0.965));      // a pressed ring near the label's edge
    disc = mix(art, disc, smoothstep(LABEL - aa, LABEL + aa, r));
    disc += (glow * uShow * 0.7 + 0.10) * smoothstep(0.05 + aa, 0.0, abs(r - R + 0.03));           // its rim catches the light
    disc += mix(uPal[0], vec3(1.0), 0.55) * exp(-r * r * 0.40) * 0.10 * uShow;                   // the spotlight on him
    vec2 k = g.xz / vec2(0.98, 0.86) / (1.02 - uLift * 0.25);
    disc *= 1.0 - (0.78 - 0.45 * min(uLift * 1.6, 1.0)) * exp(-dot(k, k) * 1.5);                 // his shadow
    col = mix(disc, col, smoothstep(R - aa, R + aa, r));
  }

  // ---- Mochi: first straight ahead; if he isn't there, look for him in the mirror under his feet
  vec3 mid = vec3(0.0, 0.62 + uLift, 0.0), a0 = eye, dir = v;
  float size = 1.42 + length(uPull), b = dot(mid - eye, v), c2 = size * size - dot(mid - eye, mid - eye) + b * b;
  float t = b - sqrt(max(c2, 0.0)), end = min(b + sqrt(max(c2, 0.0)), plane), near = 9.0, at = 0.0, mat = 0.0;
  bool mir = false, any = c2 > 0.0;
  if (!any) { t = 1.0; end = 0.0; }
  for (int i = 0; i < 88; i++) {
    if (t > end) {
      if (mir || !ground || near < px * 1.3 + 0.002) break;
      mir = true;                                                          // carry on from the record, upwards
      a0 = vec3(eye.x, -eye.y, eye.z); dir = vec3(v.x, -v.y, v.z);
      b = dot(mid - a0, dir); c2 = size * size - dot(mid - a0, mid - a0) + b * b;
      if (c2 <= 0.0) break;
      t = max(plane + 0.01, b - sqrt(c2)); end = b + sqrt(c2); near = 9.0;
      if (t > end) break;
    }
    vec2 d = mochi(a0 + dir * t - vec3(0.0, uLift, 0.0));
    if (d.x < near) { near = d.x; at = t; mat = d.y; }
    if (d.x < 0.0015) break;
    t += d.x * 0.74;
  }
  float hit = 1.0 - smoothstep(0.0015, 0.0015 + px * 1.3, near);
  if (hit > 0.0) {
    vec3 p = a0 + dir * at - vec3(0.0, uLift, 0.0), c = shade(p, dir, mat);
    c = c / (1.0 + max(max(c.r, max(c.g, c.b)) - 0.92, 0.0));
    if (mir) hit *= (length(g.xz) < LABEL ? 0.20 : 0.34) * exp(-p.y * 0.9);
    col = mix(col, c, hit);
  }

  // ---- little lights drift through the air
  for (int i = 0; i < 9; i++) {
    float h = float(i), high = fract(hash(h) + uTime * (0.012 + 0.018 * hash(h + 4.0))), z = 0.016 + 0.050 * hash(h + 2.0);
    vec2 q = s - vec2((hash(h + 9.0) - 0.5) * 8.6 + 0.2 * sin(uTime * 0.5 + h), high * 5.4 - 2.7);
    float d = dot(q, q);
    if (d < z * z * 9.0) col += uPal[i % 3] * (smoothstep(z * 1.15, z * 0.75, sqrt(d)) * 0.16 + exp(-d / (z * z)) * 0.16) * uShow * sin(high * 3.1416) * (0.5 + uBass);
  }

  // ---- the audience, at the very front
  if (s.y < -1.0) {
    col = crowd(s + vec2(0.31, 0.0), col, 0.62, -2.02, 20.0, px * 1.5);
    col = crowd(s, col, 0.92, -2.52, 70.0, px * 5.0);                      // closer = bigger and out of focus
  }

  col *= 1.0 - 0.20 * dot(s, s) / 9.0;
  col = col / (1.0 + max(max(col.r, max(col.g, col.b)) - 0.85, 0.0) * 0.8);
  frag = vec4(col + (hash(dot(gl_FragCoord.xy, vec2(0.0129, 0.7823)) + fract(uTime)) - 0.5) / 170.0, 1.0);     // a grain of noise: no steps in the dark
}`;
