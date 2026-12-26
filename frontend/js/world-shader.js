// world-shader.js - the picture behind the whole app, drawn by the graphics card (GLSL).
//
// WORLD_SHADER paints one long landscape: sky, sun or moon, clouds, hills. Every page is a place in it,
// and `uCam` says where the camera is (0 = Home, 1 = Music, 2 = Focus ...). Far things move less than near things.
//
// GLASS_SHADER then puts that picture on the screen and lays the glass panels over it: inside a panel the
// picture is softened and bent at the edges. Real glass, without a single (slow) CSS blur filter.
//
// Units: 1.0 = the window's height, (0,0) = bottom left. world.js fills in the uniforms.

const WORLD_SHADER = `#version 300 es
precision highp float;
#define HOUSE 0.44
uniform vec2 uRes;                // canvas size in pixels
uniform float uTime, uCam, uBass, uStars, uCloud, uRain, uSnow, uMist, uLight, uDust;
uniform vec3 uSky[3];             // top, middle, horizon
uniform vec3 uHill[4];            // far ... near
uniform vec3 uSunCol;
uniform vec3 uPal[3];             // the album cover's colours
uniform vec4 uLamp[8];            // lights that float up while music plays: x, y, size, strength
uniform vec3 uSun;                // x, y, 1 = moon
uniform vec4 uMoon;               // the Pomodoro moon: x, y, radius, how full (0..1)
uniform float uMoonOn, uLit;      // is it there? | how many windows of the city are lit
uniform vec2 uLook;               // the mouse moves the camera a tiny bit
out vec4 frag;

float hash(float n) { return fract(sin(n * 91.345) * 47453.5453); }
float hash2(vec2 p) { return fract(sin(dot(p, vec2(41.31, 289.17))) * 45758.5453); }
float smin(float a, float b, float k) { float h = max(k - abs(a - b), 0.0) / k; return min(a, b) - h * h * k * 0.25; }

// 1 inside, 0 outside, with an edge as soft as you ask for
float fill(float d, float soft) { return smoothstep(soft, -soft, d); }

// How much we're at place k, for something at position x in a layer that moves D per place
float place(float x, float D, float k) { return 1.0 - smoothstep(0.42, 0.78, abs(x / D - k)); }

// ------------------------------------------------------------------ sky
vec2 cloud(vec2 q) {               // a heap of balls. Returns distance and how much light falls on it
  vec3 b[5] = vec3[5](vec3(-0.66, 0.06, 0.24), vec3(-0.26, 0.24, 0.40), vec3(0.24, 0.16, 0.34), vec3(0.62, 0.04, 0.22), vec3(0.0, 0.0, 0.34));
  float d = 9.0, light = 0.0, sum = 0.0;
  for (int i = 0; i < 5; i++) {
    float e = length((q - b[i].xy) * vec2(1.0, 1.15)) - b[i].z, w = exp(-e * 9.0);
    light += w * clamp((q.y - b[i].y) / b[i].z * 0.5 + 0.55, 0.0, 1.0);
    sum += w;
    d = smin(d, e, 0.10);
  }
  return vec2(d, light / sum);
}

vec3 sky(vec2 p) {
  vec3 col = mix(uSky[2], uSky[1], smoothstep(0.24, 0.62, p.y));
  col = mix(col, uSky[0], smoothstep(0.52, 1.02, p.y));
  float asp = uRes.x / uRes.y;

  // stars: one per cell of a grid, in two sizes
  float vis = uStars * smoothstep(0.30, 0.62, p.y);
  if (vis > 0.01) {
    for (int i = 0; i < 2; i++) {
      float n = i == 0 ? 15.0 : 34.0;
      vec2 g = (p + vec2(uCam * 0.06, 0.0)) * n, id = floor(g);
      float r = hash2(id + float(i) * 17.0);
      if (r > 0.62) {
        vec2 c = id + 0.2 + 0.6 * vec2(hash2(id + 3.1), hash2(id + 7.7));
        float size = (i == 0 ? 0.026 : 0.030) * (0.5 + r);
        float tw = 0.65 + 0.35 * sin(uTime * (0.6 + r * 1.7) + r * 60.0);
        col += vis * tw * smoothstep(size * 2.2, 0.0, length(g - c)) * mix(vec3(1.0, 0.93, 0.85), vec3(0.8, 0.88, 1.0), hash(r * 9.0));
      }
    }
  }

  // aurora over the AI place
  float north = place((p.x - asp * 0.5) + uCam * asp, asp, 5.0) * (1.0 - uLight * 0.6);
  if (north > 0.01) {
    float x = p.x * 1.6 + uTime * 0.02;
    float band = 0.70 + 0.07 * sin(x * 1.7) + 0.04 * sin(x * 3.9 + 1.0);
    float up = p.y - band;
    float curtain = smoothstep(-0.015, 0.02, up) * exp(-max(up, 0.0) * 7.0) * (0.55 + 0.45 * sin(x * 9.0 + sin(x * 4.0) * 2.0));
    col += north * curtain * mix(vec3(0.20, 0.85, 0.65), vec3(0.62, 0.38, 1.0), smoothstep(0.0, 0.20, up)) * 0.55;
  }

  if (uMoonOn > 0.005) {                                             // Pomodoro: a big moon that fills up as you focus
    vec2 q = (p - uMoon.xy) / uMoon.z;
    float r = length(q), full = uMoon.w;
    col += mix(uSunCol, vec3(1.0, 0.93, 0.75), 0.6) * exp(-max(r - 1.0, 0.0) * 2.4) * (0.08 + 0.34 * full) * uMoonOn;
    if (r < 1.02) {
      float edge = sqrt(max(1.0 - q.y * q.y, 0.0));
      float lit = smoothstep(-0.05, 0.05, q.x - (1.0 - 2.0 * full) * edge) * smoothstep(0.0, 0.02, full);
      float spots = 0.0;                                             // its soft grey seas
      spots += 0.10 * smoothstep(0.30, 0.22, length(q - vec2(-0.32, 0.34))) + 0.09 * smoothstep(0.42, 0.32, length(q - vec2(0.28, -0.12)));
      spots += 0.08 * smoothstep(0.20, 0.14, length(q - vec2(-0.10, -0.48))) + 0.07 * smoothstep(0.15, 0.10, length(q - vec2(0.44, 0.48))) + 0.06 * smoothstep(0.13, 0.08, length(q - vec2(-0.60, -0.14)));
      float round_ = sqrt(max(1.0 - r * r, 0.0));
      vec3 day = vec3(1.0, 0.955, 0.83) * (0.80 + 0.20 * round_) - spots, night = mix(col, uSky[2], 0.16) * (1.0 - spots * 0.8) + 0.02;
      col = mix(col, mix(night, day, lit), fill(r - 1.0, 0.012) * uMoonOn);
    }
  }

  // sun or moon, and the light around it
  float d = length(p - uSun.xy), there = 1.0 - uMoonOn;
  col = mix(col, uSunCol, clamp((exp(-d * 11.0) * 0.50 + exp(-d * 3.4) * 0.26) * (uSun.z > 0.5 ? 0.55 : 1.0), 0.0, 1.0) * there);
  if (uSun.z > 0.5) {
    float r = 0.034, full = length(p - uSun.xy) - r, bite = length(p - uSun.xy - vec2(-0.017, 0.010)) - r * 0.92;
    col = mix(col, vec3(1.0, 0.965, 0.87), fill(max(full, -bite), 0.0016) * there);
  } else {
    col = mix(col, mix(vec3(1.0, 0.97, 0.84), uSunCol, 0.25), fill(d - 0.038, 0.0018) * there);
  }

  // clouds drift slowly
  if (uCloud > 0.01) {
    float span = asp + 1.0;
    for (int i = 0; i < 6; i++) {
      float f = float(i), r = hash(f * 3.7 + 0.2), size = 0.075 + 0.075 * r, far = 1.0 - r;
      float x = mod((f + 0.7 * hash(f * 1.9)) / 6.0 * span + uTime * (0.0016 + 0.002 * r) - uCam * (0.10 + 0.25 * r), span) - 0.5;
      vec2 q = (p - vec2(x, 0.60 + 0.12 * far + 0.20 * hash(f * 5.1 + 0.4))) / size;
      if (abs(q.x) > 1.3 || abs(q.y) > 1.0) continue;
      vec2 c = cloud(q);
      vec3 low = mix(uSky[1], uSky[2], 0.45), high = mix(mix(uSky[2], vec3(1.0), mix(0.45, 0.9, uLight)), uSunCol, 0.20);
      float a = fill(c.x, 0.03) * smoothstep(-0.42, 0.06, q.y);     // melts away underneath
      col = mix(col, mix(low, high, c.y * (0.5 + 0.5 * smoothstep(-0.3, 0.5, q.y))), a * uCloud * (0.62 + 0.3 * r));
    }
  }
  return col;
}

// ------------------------------------------------------------------ land
float ridge(int i, float x) {
  if (i == 0) return 0.440 + 0.050 * sin(x * 2.3 + 0.7) + 0.026 * sin(x * 5.1 + 2.0) + 0.010 * sin(x * 11.0);
  if (i == 1) return 0.375 + 0.045 * sin(x * 1.9 + 2.6) + 0.018 * sin(x * 4.4 + 0.3);
  if (i == 2) return 0.300 + 0.034 * sin(x * 1.5 + 4.9) + 0.012 * sin(x * 3.7 + 1.0);
  return 0.130 + 0.034 * sin(x * 1.2 + 0.9) + 0.012 * sin(x * 2.9 + 3.0);
}

// Round trees near Home and Tools, pines around the lake. Returns distance and light.
vec2 trees(vec2 q, float base, float cell, float seed, float pine) {
  float id = floor(q.x / cell), r = hash(id + seed);
  if (r < 0.45) return vec2(1.0, 0.0);
  float x = q.x - (id + 0.32 + 0.36 * hash(id + seed + 5.0)) * cell, y = q.y - base, h = cell * (0.34 + 0.42 * r * r);
  if (pine > 0.5) {
    float t = clamp(y / (h * 1.5), 0.0, 1.0), w = h * 0.36 * (1.0 - t) * (0.66 + 0.34 * (1.0 - fract(t * 3.0)));
    return vec2(max(abs(x) - w, max(-y - 0.02, y - h * 1.5)), clamp(x / max(w, 0.001) * -0.5 + 0.5, 0.0, 1.0) * 0.6);
  }
  float crown = min(length(vec2(x, y - h * 0.92)) - h * 0.40, length(vec2(x - h * 0.24, y - h * 0.72)) - h * 0.27);
  crown = min(crown, length(vec2(x + h * 0.25, y - h * 0.70)) - h * 0.25);
  float trunk = max(abs(x) - h * 0.045, max(-y - 0.02, y - h * 0.7));
  return vec2(min(crown, trunk), crown < 0.001 ? clamp((y - h * 0.55) / (h * 0.8), 0.0, 1.0) : 0.0);
}

// How far row i has scrolled past, and how high it is there. i: 0 = far away ... 3 = right in front of us
vec3 row(int i, vec2 p, float asp) {
  float D = i == 0 ? 0.30 * asp : i == 1 ? 0.62 * asp : i == 2 ? 1.05 * asp : 1.60 * asp, f = float(i);
  float x = p.x - asp * 0.5 + uCam * D + uLook.x * (0.004 + 0.008 * f), h = ridge(i, x) + uLook.y * 0.004 * f;
  float puffy = place(x, D, 5.0);                                    // AI: above a sea of clouds
  if (puffy > 0.0) h = mix(h, 0.10 + 0.085 * (3.0 - f) + 0.045 * abs(sin(x * 4.2 + f * 1.3)) + 0.03 * abs(sin(x * 9.1 + 2.0)), puffy);
  return vec3(x, h, D);
}

// Draws one row of hills over col
vec3 hills(int i, vec2 p, vec3 col, float asp) {
  vec3 at = row(i, p, asp);
  float x = at.x, h = at.y, D = at.z, f = float(i), puffy = place(x, D, 5.0);
  float d = p.y - h;
  vec3 c = mix(uHill[i], mix(vec3(1.0), uSky[2], 0.55), puffy * mix(0.16 + 0.10 * f, 0.75, uLight));

  if (i == 1) {                                                      // Cyber: a skyline with lit windows
    float city = place(x, D, 4.0), w = 0.052, id = floor(x / w), in_ = fract(x / w);
    float bh = (0.07 + 0.17 * hash(id * 1.7)) * city;
    float b = max(abs(in_ - 0.5) * w - w * (0.36 + 0.10 * hash(id)), p.y - h - bh);
    vec2 cell = vec2(in_ * 4.0, p.y * 62.0), win = fract(cell);
    float on = step(1.0 - uLit, hash2(vec2(id * 4.0 + floor(cell.x), floor(cell.y))));
    on *= step(0.28, win.x) * step(win.x, 0.72) * step(0.35, win.y) * step(win.y, 0.75) * step(b, 0.0) * step(0.02, city);
    if (city > 0.02) d = min(d, b);
    c = mix(c, mix(vec3(1.0, 0.80, 0.52), vec3(0.45, 0.85, 1.0), hash(id * 3.3)), on * (0.75 - 0.35 * uLight));
  }
  if (i == 1 || i == 2) {                                            // trees around Home, Focus and Tools
    float lake = place(x, D, 2.0), wood = max(place(x, D, 0.0), max(place(x, D, 3.0), lake));
    if (wood > 0.5) {
      vec2 t = trees(vec2(x, p.y), h, i == 1 ? 0.075 : 0.135, f * 9.0, lake);
      if (t.x < d) { d = t.x; c = mix(c * 0.92, mix(c, uSunCol, mix(0.42, 0.24, uLight)), t.y * t.y * 0.8); }
    }
  }
  if (i == 2) {                                                      // Mochi's own little house on the Home hill
    vec2 q = vec2(x - HOUSE, p.y - ridge(2, HOUSE)) / 1.25;
    if (abs(q.x) < 0.1 && q.y < 0.12) {
      float dome = max(length(vec2(q.x, q.y * 1.12)) - 0.058, -q.y - 0.03);
      float chimney = max(abs(q.x - 0.028) - 0.007, abs(q.y - 0.055) - 0.020);
      float e = min(dome, chimney) * 1.25;
      if (e < d) { d = e; c = mix(uHill[2], uHill[3], 0.35) + uSunCol * smoothstep(0.018, 0.06, q.y) * 0.16; }
      float door = max(length(vec2(q.x + 0.014, (q.y - 0.004) * 0.85)) - 0.017, -q.y - 0.006), win = length(q - vec2(0.022, 0.020)) - 0.0085;
      c = mix(c, vec3(1.0, 0.78, 0.45), fill(min(door, win), 0.0014) * mix(0.95, 0.75, uLight));
    }
    col += vec3(1.0, 0.62, 0.3) * exp(-length(q + vec2(0.01, 0.0)) * 22.0) * 0.30 * (1.0 - uLight);
  }

  float below = max(0.0, h - p.y);
  c = mix(c, uSky[2], (0.30 - 0.07 * f) * exp(-below * 9.0) + uMist * (0.5 - 0.11 * f));                     // haze
  c += uSunCol * exp(-below * 70.0) * exp(-abs(p.x - uSun.x) * 1.7) * (0.30 - 0.03 * f) * (uSun.z > 0.5 ? 0.45 : 1.0);   // light on the crest
  c += (i == 1 ? uPal[1] : i == 2 ? uPal[2] : uPal[0]) * uDust * (0.05 + uBass * 0.16) * exp(-below * 14.0);  // the music's colours
  return mix(col, c, fill(d, 0.0016));
}

// ------------------------------------------------------------------ air: rain, snow, lights
vec3 air(vec2 p, vec3 col) {
  if (uRain > 0.01) {
    for (int i = 0; i < 2; i++) {
      float s = i == 0 ? 34.0 : 60.0;
      vec2 q = vec2(p.x + p.y * 0.10, p.y + uTime * (i == 0 ? 0.95 : 0.65)) * vec2(s, 5.0);
      vec2 id = floor(q);
      float on = step(0.72, hash2(id)), x = fract(q.x) - 0.5;
      col += uRain * on * smoothstep(0.09, 0.0, abs(x)) * smoothstep(0.0, 0.5, fract(q.y)) * smoothstep(1.0, 0.8, fract(q.y)) * vec3(0.30, 0.36, 0.46);
    }
  }
  if (uSnow > 0.01) {
    for (int i = 0; i < 3; i++) {
      float s = 9.0 + 7.0 * float(i);
      vec2 q = vec2(p.x + 0.03 * sin(uTime * 0.7 + p.y * 5.0 + float(i)), p.y + uTime * (0.10 - 0.02 * float(i))) * s;
      vec2 id = floor(q), c = 0.25 + 0.5 * vec2(hash2(id), hash2(id + 9.0));
      col = mix(col, vec3(1.0), uSnow * 0.8 * smoothstep(0.10, 0.03, length(fract(q) - c)) * step(0.45, hash2(id + 4.0)));
    }
  }
  // music: soft lights in the cover's colours float up like lanterns
  if (uDust > 0.01) {
    for (int i = 0; i < 8; i++) {
      vec4 a = uLamp[i];
      vec2 q = p - a.xy;
      float dd = dot(q, q), rr = a.z * a.z;
      if (dd > rr * 26.0) continue;
      col += (i % 3 == 0 ? uPal[0] : i % 3 == 1 ? uPal[1] : uPal[2]) * (smoothstep(a.z * 1.25, a.z * 0.55, sqrt(dd)) * 0.40 + exp(-dd / (rr * 5.0)) * 0.24) * a.w;
    }
  }
  return col;
}

void main() {
  vec2 p = gl_FragCoord.xy / uRes.y, v = p;
  float asp = uRes.x / uRes.y;

  // Focus: a still lake. Where there's water we simply look at the mirrored spot instead.
  float lakeX = p.x - asp * 0.5 + uCam * 1.05 * asp + uLook.x * 0.02, level = 0.262 - 0.42 * (1.0 - place(lakeX, 1.05 * asp, 2.0));
  float depth = level - p.y, water = fill(-depth, 0.0012), wave = 0.0;
  if (water > 0.5) {
    wave = sin(p.y * 300.0 + sin(p.x * 11.0 + uTime * 0.4) * 2.0 + uTime * 0.8) * (0.0012 + depth * 0.022);
    v = vec2(p.x + wave, 2.0 * level - p.y + depth * 0.45);
  }
  int first = -1;                                                    // the nearest row that hides everything behind it here
  if (v.y < 0.70) for (int i = 2; i >= 0; i--) if (v.y < row(i, v, asp).y - 0.004) { first = i; break; }
  if (p.y < row(3, p, asp).y - 0.004) first = 3;
  vec3 col = first < 0 ? sky(v) : vec3(0.0);
  if (v.y < 0.76) {
    if (first <= 0) col = hills(0, v, col, asp);
    if (first <= 1) col = hills(1, v, col, asp);
    if (first <= 2) col = hills(2, v, col, asp);
  }
  if (water > 0.5) {
    col = mix(col, uHill[3], 0.16 + depth * 0.9);
    float path = exp(-abs(p.x + wave * 3.0 - mix(uSun.x, uMoon.x, uMoonOn)) * (22.0 - depth * 40.0));         // the sun's road over the water
    col += uSunCol * path * (0.10 + 0.40 * step(0.62, fract(p.y * 52.0 + sin(p.x * 40.0 + uTime * 0.5) * 0.25))) * 0.6;
    col += uSky[2] * exp(-depth * 260.0) * 0.35;                                       // a bright line at the shore
  }
  if (p.y < 0.30 || uCam > 4.0) col = hills(3, p, col, asp);
  col = air(p, col);
  frag = vec4(col + (hash2(gl_FragCoord.xy) - 0.5) / 200.0, 1.0);    // a breath of noise: no colour steps in the sky
}`;

const GLASS_SHADER = `#version 300 es
precision highp float;
#define PANELS 26
uniform sampler2D uWorld;         // the picture above, with its smaller (softer) copies
uniform vec2 uRes;                // canvas size in pixels
uniform float uPx, uLight;        // pixels per CSS pixel
uniform vec3 uSunCol, uSun;
uniform int uN;
uniform vec4 uRect[PANELS];       // x, y, width, height in CSS px from the top left
uniform vec4 uMeta[PANELS];       // corner radius, clip top, clip bottom, opacity
uniform vec4 uTint;               // the glass' own colour and how strong it is
out vec4 frag;

float hash2(vec2 p) { return fract(sin(dot(p, vec2(41.31, 289.17))) * 45758.5453); }
float roundBox(vec2 p, vec2 b, float r) { vec2 q = abs(p) - b + r; return min(max(q.x, q.y), 0.0) + length(max(q, 0.0)) - r; }

// The world, softened: a few looks in a spiral, each into one of its smaller copies. r in pixels.
vec3 frost(vec2 uv, float r) {
  vec3 sum = vec3(0.0);
  float lod = log2(max(r * 0.55, 1.0)), turn = hash2(gl_FragCoord.xy) * 0.8;
  for (int i = 0; i < 9; i++) {
    float a = float(i) * 2.39996 + turn, d = sqrt((float(i) + 0.5) / 9.0) * r;
    sum += textureLod(uWorld, uv + vec2(cos(a), sin(a)) * d / uRes, lod).rgb;
  }
  return sum / 9.0;
}

void main() {
  vec2 px = vec2(gl_FragCoord.x, uRes.y - gl_FragCoord.y) / uPx;      // CSS px from the top left
  vec2 uv = gl_FragCoord.xy / uRes;
  float shadow = 0.0, dist = 0.0;
  vec4 R = vec4(0.0), M = vec4(0.0);
  for (int i = 0; i < PANELS; i++) {
    if (i >= uN) break;
    vec4 r = uRect[i], m = uMeta[i];
    vec2 q = px - r.xy - r.zw * 0.5;
    m.w *= smoothstep(-2.0, 3.0, px.y - m.y) * smoothstep(0.0, 22.0, m.z - px.y);      // scrolled out of its list: fades away
    if (m.w < 0.001) continue;
    float d = roundBox(q, r.zw * 0.5, m.x);
    if (d < 0.75) { R = r; M = m; dist = d; }
    shadow = max(shadow, m.w * smoothstep(30.0, -8.0, roundBox(q - vec2(0.0, 9.0), r.zw * 0.5, m.x)));
  }
  vec3 col = textureLod(uWorld, uv, 0.0).rgb * (1.0 - mix(0.36, 0.13, uLight) * shadow);
  if (M.w > 0.0) {
    vec2 c = R.xy + R.zw * 0.5, b = R.zw * 0.5, q = px - c;
    vec2 n = vec2(roundBox(q + vec2(0.7, 0.0), b, M.x) - roundBox(q - vec2(0.7, 0.0), b, M.x),
                  roundBox(q + vec2(0.0, 0.7), b, M.x) - roundBox(q - vec2(0.0, 0.7), b, M.x));
    n /= max(length(n), 0.001);
    float in_ = max(-dist, 0.0), k = clamp(1.0 - in_ / min(20.0, min(R.z, R.w) * 0.34), 0.0, 1.0);
    k = k * k * k;
    vec2 bend = vec2(n.x, -n.y) * -k * 46.0 * uPx / uRes;             // the edge pulls the world inwards
    float r = mix(26.0, 3.0, k) * uPx;
    vec3 g = frost(uv + bend, r);
    if (k > 0.03) {                                                   // and colours part a little there
      float lod = log2(max(r * 0.55, 1.0));
      g.r = mix(g.r, textureLod(uWorld, uv + bend * 0.80, lod).r, 0.8);
      g.b = mix(g.b, textureLod(uWorld, uv + bend * 1.22, lod).b, 0.8);
    }
    g = mix(vec3(dot(g, vec3(0.3, 0.59, 0.11))), g, 1.25);            // glass keeps its colour lively
    g = mix(g, uTint.rgb, uTint.a * (1.0 - 0.55 * k));

    // light: the side facing the sun or moon catches it, the opposite edge a little too
    float H = uRes.y / uPx;
    float facing = dot(n, normalize(vec2(uSun.x * H, (1.0 - uSun.y) * H) - c));
    float rim = smoothstep(1.7, 0.3, abs(in_ - 0.9)) * (0.16 + 0.70 * pow(max(facing, 0.0), 2.0) + 0.30 * pow(max(-facing, 0.0), 3.0));
    g += mix(vec3(1.0), uSunCol, 0.35) * rim * mix(0.62, 0.85, uLight);
    g += k * (0.05 + 0.10 * max(facing, 0.0)) * mix(0.8, 1.2, uLight);
    g += 0.030 * (1.0 - smoothstep(0.0, 0.5, (px.y - R.y) / R.w));
    col = mix(col, g, M.w * smoothstep(0.75, -0.75, dist));
  }
  frag = vec4(col + (hash2(gl_FragCoord.xy + 7.0) - 0.5) / 220.0, 1.0);
}`;
