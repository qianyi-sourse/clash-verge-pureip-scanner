/**
 * PureIP Radar Command — 1:1 Northstar 风格真实卫星夜景 3D 地球引擎
 * 优先使用原生 WebGL 1.0 + 2048x1024 本地 NASA 卫星纹理（/static/earth_night.jpg & /static/earth_day.jpg）
 * 若浏览器/显卡禁用了 WebGL，则自动无缝切换至纯 Canvas 2D 正射投影真实 NASA 卫星球体渲染，彻底告别旧版点阵地球。
 */
(function (global) {
  "use strict";

  const DEG2RAD = Math.PI / 180;

  function createSphereMesh(latSeg, lonSeg, radius) {
    const pos = [], norm = [], uv = [], idx = [];
    for (let y = 0; y <= latSeg; y++) {
      const v = y / latSeg;
      const lat = (0.5 - v) * Math.PI;
      const cosLat = Math.cos(lat);
      const sinLat = Math.sin(lat);
      for (let x = 0; x <= lonSeg; x++) {
        const u = x / lonSeg;
        const lon = (u - 0.5) * Math.PI * 2;
        const nx = cosLat * Math.sin(lon);
        const ny = sinLat;
        const nz = cosLat * Math.cos(lon);
        pos.push(nx * radius, ny * radius, nz * radius);
        norm.push(nx, ny, nz);
        uv.push(u, v);
      }
    }
    for (let y = 0; y < latSeg; y++) {
      for (let x = 0; x < lonSeg; x++) {
        const a = y * (lonSeg + 1) + x;
        const b = a + lonSeg + 1;
        idx.push(a, b, a + 1, b, b + 1, a + 1);
      }
    }
    return {
      pos: new Float32Array(pos),
      norm: new Float32Array(norm),
      uv: new Float32Array(uv),
      idx: new Uint16Array(idx),
    };
  }

  function createGraticuleLines(radius) {
    const pts = [];
    const pushSeg = (lon1, lat1, lon2, lat2) => {
      const p1 = lat1 * DEG2RAD, l1 = lon1 * DEG2RAD;
      const p2 = lat2 * DEG2RAD, l2 = lon2 * DEG2RAD;
      const c1 = Math.cos(p1), c2 = Math.cos(p2);
      pts.push(
        c1 * Math.sin(l1) * radius, Math.sin(p1) * radius, c1 * Math.cos(l1) * radius,
        c2 * Math.sin(l2) * radius, Math.sin(p2) * radius, c2 * Math.cos(l2) * radius
      );
    };
    for (let lat = -60; lat <= 60; lat += 30) {
      for (let lon = -180; lon < 180; lon += 6) {
        pushSeg(lon, lat, lon + 6, lat);
      }
    }
    for (let lon = -180; lon < 180; lon += 30) {
      for (let lat = -80; lat < 80; lat += 6) {
        pushSeg(lon, lat, lon, lat + 6);
      }
    }
    return new Float32Array(pts);
  }

  function createAuroraRibbon(segs) {
    const pos = [], uv = [], idx = [];
    for (let i = 0; i <= segs; i++) {
      const u = i / segs;
      const lon = u * Math.PI * 2;
      const baseLat = (69.0 + Math.sin(lon * 3.0) * 2.5 + Math.cos(lon * 2.0) * 1.5) * DEG2RAD;
      const c = Math.cos(baseLat), s = Math.sin(baseLat);
      const dx = c * Math.sin(lon), dy = s, dz = c * Math.cos(lon);
      pos.push(dx * 1.012, dy * 1.012, dz * 1.012);
      uv.push(u, 0);
      pos.push(dx * 1.088, dy * 1.088, dz * 1.088);
      uv.push(u, 1);
    }
    for (let i = 0; i < segs; i++) {
      const a = i * 2;
      idx.push(a, a + 1, a + 2, a + 1, a + 3, a + 2);
    }
    return {
      pos: new Float32Array(pos),
      uv: new Float32Array(uv),
      idx: new Uint16Array(idx),
    };
  }

  function compileShader(gl, type, src, label) {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      console.warn("[PureIPWebGLGlobe] Shader compile failed:", label, gl.getShaderInfoLog(sh));
      gl.deleteShader(sh);
      return null;
    }
    return sh;
  }

  function createProgram(gl, vsSrc, fsSrc, label) {
    const vs = compileShader(gl, gl.VERTEX_SHADER, vsSrc, label + "_VS");
    const fs = compileShader(gl, gl.FRAGMENT_SHADER, fsSrc, label + "_FS");
    if (!vs || !fs) return null;
    const p = gl.createProgram();
    gl.attachShader(p, vs);
    gl.attachShader(p, fs);
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) {
      console.warn("[PureIPWebGLGlobe] Program link failed:", label, gl.getProgramInfoLog(p));
      gl.deleteProgram(p);
      return null;
    }
    return p;
  }

  const EARTH_VS = `
    attribute vec3 aPos;
    attribute vec3 aNorm;
    attribute vec2 aUV;
    uniform float uSinY, uCosY, uSinP, uCosP;
    uniform vec2 uCenter;
    uniform vec2 uViewport;
    uniform float uRadius;
    varying vec2 vUV;
    varying vec3 vViewNorm;
    void main() {
      float x1 = aPos.x * uCosY + aPos.z * uSinY;
      float z1 = -aPos.x * uSinY + aPos.z * uCosY;
      float y2 = aPos.y * uCosP - z1 * uSinP;
      float z2 = aPos.y * uSinP + z1 * uCosP;
      float sx = uCenter.x + x1 * uRadius;
      float sy = uCenter.y - y2 * uRadius;
      vec2 ndc = vec2((sx / uViewport.x) * 2.0 - 1.0, 1.0 - (sy / uViewport.y) * 2.0);
      gl_Position = vec4(ndc, -z2 * 0.45, 1.0);
      vUV = aUV;
      vViewNorm = normalize(vec3(x1, y2, z2));
    }
  `;

  const EARTH_FS = `
    precision mediump float;
    uniform sampler2D uTex;
    uniform float uDark;
    varying vec2 vUV;
    varying vec3 vViewNorm;
    void main() {
      vec3 tex = texture2D(uTex, vUV).rgb;
      vec3 N = normalize(vViewNorm);
      vec3 L = normalize(vec3(-0.38, 0.34, 0.86));
      vec3 V = vec3(0.0, 0.0, 1.0);
      float diff = max(dot(N, L), 0.0);
      float fresnel = pow(1.0 - max(dot(N, V), 0.0), 3.1);
      float cityMask = smoothstep(0.32, 0.72, tex.r - tex.b * 0.45);
      float shade = uDark > 0.5 ? mix(0.76 + 0.44 * diff, 1.22, cityMask) : (0.86 + 0.22 * diff);
      vec3 lit = tex * shade;
      vec3 H = normalize(L + V);
      float oceanMask = smoothstep(0.08, 0.28, tex.b - tex.r);
      float spec = pow(max(dot(N, H), 0.0), 26.0) * oceanMask * (uDark > 0.5 ? 0.22 : 0.10);
      vec3 atmo = uDark > 0.5 ? vec3(0.24, 0.72, 1.0) : vec3(0.25, 0.54, 0.96);
      vec3 col = lit + vec3(0.32, 0.62, 1.0) * spec + atmo * fresnel * (uDark > 0.5 ? 0.88 : 0.32);
      gl_FragColor = vec4(col, 1.0);
    }
  `;

  const LINE_VS = `
    attribute vec3 aPos;
    uniform float uSinY, uCosY, uSinP, uCosP;
    uniform vec2 uCenter;
    uniform vec2 uViewport;
    uniform float uRadius;
    varying float vZ;
    void main() {
      float x1 = aPos.x * uCosY + aPos.z * uSinY;
      float z1 = -aPos.x * uSinY + aPos.z * uCosY;
      float y2 = aPos.y * uCosP - z1 * uSinP;
      float z2 = aPos.y * uSinP + z1 * uCosP;
      float sx = uCenter.x + x1 * uRadius;
      float sy = uCenter.y - y2 * uRadius;
      vec2 ndc = vec2((sx / uViewport.x) * 2.0 - 1.0, 1.0 - (sy / uViewport.y) * 2.0);
      gl_Position = vec4(ndc, -z2 * 0.45, 1.0);
      vZ = z2;
    }
  `;

  const LINE_FS = `
    precision mediump float;
    uniform vec4 uColor;
    varying float vZ;
    void main() {
      if (vZ < 0.02) discard;
      float fade = smoothstep(0.02, 0.35, vZ);
      gl_FragColor = vec4(uColor.rgb, uColor.a * fade);
    }
  `;

  const AURORA_VS = `
    precision mediump float;
    attribute vec3 aPos;
    attribute vec2 aUV;
    uniform float uSinY, uCosY, uSinP, uCosP;
    uniform vec2 uCenter;
    uniform vec2 uViewport;
    uniform float uRadius;
    uniform float uTime;
    varying vec2 vUV;
    varying float vZ;
    void main() {
      float wave = sin(aUV.x * 25.1327 + uTime * 1.4) * 0.015 * aUV.y;
      vec3 p = aPos * (1.0 + wave);
      float x1 = p.x * uCosY + p.z * uSinY;
      float z1 = -p.x * uSinY + p.z * uCosY;
      float y2 = p.y * uCosP - z1 * uSinP;
      float z2 = p.y * uSinP + z1 * uCosP;
      float sx = uCenter.x + x1 * uRadius;
      float sy = uCenter.y - y2 * uRadius;
      vec2 ndc = vec2((sx / uViewport.x) * 2.0 - 1.0, 1.0 - (sy / uViewport.y) * 2.0);
      gl_Position = vec4(ndc, -z2 * 0.45, 1.0);
      vUV = aUV;
      vZ = z2;
    }
  `;

  const AURORA_FS = `
    precision mediump float;
    uniform float uTime;
    varying vec2 vUV;
    varying float vZ;
    void main() {
      if (vZ < -0.06) discard;
      float curtain = sin(vUV.x * 37.699 + uTime * 1.7) * 0.5 + 0.5;
      float shimmer = sin(vUV.x * 18.849 - uTime * 1.1) * 0.5 + 0.5;
      float vFade = smoothstep(0.0, 0.22, vUV.y) * (1.0 - smoothstep(0.32, 1.0, vUV.y));
      float frontFade = smoothstep(-0.06, 0.28, vZ);
      float alpha = vFade * frontFade * (0.20 + 0.36 * curtain * shimmer);
      vec3 col = mix(vec3(0.10, 0.90, 0.66), vec3(0.22, 0.78, 0.98), vUV.y);
      gl_FragColor = vec4(col, alpha);
    }
  `;

  /**
   * 纯 Canvas 2D 正射投影 NASA 卫星纹理渲染器（当显卡或浏览器禁用 WebGL 时的真实卫星兜底方案）
   */
  class SoftwareNASAEarth {
    constructor() {
      this.canvas = null;
      this.ctx = null;
      this.texData = { dark: null, light: null };
      this.texW = 0;
      this.texH = 0;
      this.buf = document.createElement("canvas");
      this.bufSize = 240;
      this.buf.width = this.bufSize;
      this.buf.height = this.bufSize;
      this.bctx = this.buf.getContext("2d");
      this.outImg = this.bctx.createImageData(this.bufSize, this.bufSize);
      this.ready = false;
      this.dpr = 1;
    }

    init(canvas) {
      if (!canvas) return false;
      this.canvas = canvas;
      this.ctx = canvas.getContext("2d");
      if (!this.ctx) return false;
      this._loadTex("dark", "/static/earth_night.jpg?v=632");
      this._loadTex("light", "/static/earth_day.jpg?v=632");
      this.ready = true;
      return true;
    }

    _loadTex(slot, url) {
      const img = new Image();
      img.onload = () => {
        const w = 1024;
        const h = 512;
        const off = document.createElement("canvas");
        off.width = w;
        off.height = h;
        const octx = off.getContext("2d");
        octx.drawImage(img, 0, 0, w, h);
        this.texData[slot] = octx.getImageData(0, 0, w, h).data;
        this.texW = w;
        this.texH = h;
      };
      img.src = url;
    }

    resize(cw, ch, dpr) {
      if (!this.ready) return;
      this.dpr = dpr || 1;
      const w = Math.round(cw * this.dpr);
      const h = Math.round(ch * this.dpr);
      if (this.canvas.width !== w || this.canvas.height !== h) {
        this.canvas.width = w;
        this.canvas.height = h;
      }
      this.ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    }

    clear() {
      if (!this.ready) return;
      this.ctx.clearRect(0, 0, this.canvas.width / this.dpr, this.canvas.height / this.dpr);
    }

    render(globeState, cw, ch, now, dark) {
      if (!this.ready) return false;
      const src = dark ? this.texData.dark : this.texData.light;
      if (!src || !this.texW) return false;
      const N = this.bufSize;
      const half = N * 0.5;
      const invHalf = 1 / half;
      const out = this.outImg.data;
      const { sinY, cosY, sinP, cosP } = globeState;
      const W = this.texW;
      const H = this.texH;
      const INV_2PI = 1 / (Math.PI * 2);
      const INV_PI = 1 / Math.PI;

      let p = 0;
      for (let py = 0; py < N; py++) {
        const y2 = (half - py - 0.5) * invHalf;
        const y2Sq = y2 * y2;
        for (let px = 0; px < N; px++, p += 4) {
          const x1 = (px + 0.5 - half) * invHalf;
          const r2 = x1 * x1 + y2Sq;
          if (r2 > 1.0) {
            out[p + 3] = 0;
            continue;
          }
          const z2 = Math.sqrt(1.0 - r2);
          // 逆旋转回球体模型坐标
          const y0 = y2 * cosP + z2 * sinP;
          const z1 = -y2 * sinP + z2 * cosP;
          const x0 = x1 * cosY - z1 * sinY;
          const z0 = x1 * sinY + z1 * cosY;

          const lat = Math.asin(Math.max(-1, Math.min(1, y0)));
          const lon = Math.atan2(x0, z0);
          let u = lon * INV_2PI + 0.5;
          let v = 0.5 - lat * INV_PI;
          const tx = Math.min(W - 1, Math.max(0, (u * W) | 0));
          const ty = Math.min(H - 1, Math.max(0, (v * H) | 0));
          const si = (ty * W + tx) * 4;

          // 柔和球面光照 + 青蓝菲涅尔边缘
          const ndl = Math.max(0, -0.36 * x1 + 0.34 * y2 + 0.86 * z2);
          const fres = Math.pow(1.0 - z2, 3.0);
          const shade = dark ? (0.76 + 0.42 * ndl) : (0.86 + 0.22 * ndl);
          const ar = dark ? 60 : 64;
          const ag = dark ? 184 : 138;
          const ab = dark ? 255 : 245;
          const fa = fres * (dark ? 0.82 : 0.30);

          out[p] = Math.min(255, src[si] * shade + ar * fa);
          out[p + 1] = Math.min(255, src[si + 1] * shade + ag * fa);
          out[p + 2] = Math.min(255, src[si + 2] * shade + ab * fa);
          out[p + 3] = r2 > 0.985 ? ((1.0 - r2) / 0.015 * 255) | 0 : 255;
        }
      }

      this.bctx.putImageData(this.outImg, 0, 0);
      this.ctx.clearRect(0, 0, cw, ch);
      this.ctx.save();
      this.ctx.imageSmoothingEnabled = true;
      this.ctx.imageSmoothingQuality = "high";
      this.ctx.drawImage(this.buf, globeState.cx - globeState.R, globeState.cy - globeState.R, globeState.R * 2, globeState.R * 2);
      this.ctx.restore();
      return true;
    }
  }

  class WebGLNightEarth {
    constructor() {
      this.ready = false;
      this.gl = null;
      this.canvas = null;
      this.anisoExt = null;
      this.textures = { dark: null, light: null };
      this.loaded = { dark: false, light: false };
      this.swFallback = null;
    }

    init(canvas) {
      if (!canvas) return false;
      this.canvas = canvas;
      const opts = { alpha: true, antialias: true, premultipliedAlpha: true };
      const gl = canvas.getContext("webgl", opts)
        || canvas.getContext("experimental-webgl", opts)
        || canvas.getContext("webgl");
      if (!gl) {
        console.warn("[PureIPWebGLGlobe] WebGL unavailable, falling back to Canvas 2D NASA satellite globe.");
        this.swFallback = new SoftwareNASAEarth();
        this.ready = this.swFallback.init(canvas);
        return this.ready;
      }
      this.gl = gl;
      this.anisoExt = gl.getExtension("EXT_texture_filter_anisotropic")
        || gl.getExtension("WEBKIT_EXT_texture_filter_anisotropic")
        || gl.getExtension("MOZ_EXT_texture_filter_anisotropic");

      this.earthProg = createProgram(gl, EARTH_VS, EARTH_FS, "EARTH");
      this.lineProg = createProgram(gl, LINE_VS, LINE_FS, "LINE");
      this.auroraProg = createProgram(gl, AURORA_VS, AURORA_FS, "AURORA");
      if (!this.earthProg) {
        console.warn("[PureIPWebGLGlobe] EARTH shader failed, falling back to Canvas 2D NASA satellite globe.");
        this.gl = null;
        this.swFallback = new SoftwareNASAEarth();
        this.ready = this.swFallback.init(canvas);
        return this.ready;
      }

      const sphere = createSphereMesh(48, 64, 1.0);
      this.sphereCount = sphere.idx.length;
      this.vboPos = this._buf(gl.ARRAY_BUFFER, sphere.pos);
      this.vboNorm = this._buf(gl.ARRAY_BUFFER, sphere.norm);
      this.vboUV = this._buf(gl.ARRAY_BUFFER, sphere.uv);
      this.iboSphere = this._buf(gl.ELEMENT_ARRAY_BUFFER, sphere.idx);

      const grat = createGraticuleLines(1.0025);
      this.gratCount = grat.length / 3;
      this.vboGrat = this._buf(gl.ARRAY_BUFFER, grat);

      const aurora = createAuroraRibbon(96);
      this.auroraCount = aurora.idx.length;
      this.vboAuPos = this._buf(gl.ARRAY_BUFFER, aurora.pos);
      this.vboAuUV = this._buf(gl.ARRAY_BUFFER, aurora.uv);
      this.iboAurora = this._buf(gl.ELEMENT_ARRAY_BUFFER, aurora.idx);

      this.textures.dark = this._createSolidTex(9, 25, 56);
      this.textures.light = this._createSolidTex(191, 219, 254);
      this._loadRemoteTex("dark", "/static/earth_night.jpg?v=632");
      this._loadRemoteTex("light", "/static/earth_day.jpg?v=632");

      this.eLoc = {
        aPos: gl.getAttribLocation(this.earthProg, "aPos"),
        aNorm: gl.getAttribLocation(this.earthProg, "aNorm"),
        aUV: gl.getAttribLocation(this.earthProg, "aUV"),
        uSinY: gl.getUniformLocation(this.earthProg, "uSinY"),
        uCosY: gl.getUniformLocation(this.earthProg, "uCosY"),
        uSinP: gl.getUniformLocation(this.earthProg, "uSinP"),
        uCosP: gl.getUniformLocation(this.earthProg, "uCosP"),
        uCenter: gl.getUniformLocation(this.earthProg, "uCenter"),
        uViewport: gl.getUniformLocation(this.earthProg, "uViewport"),
        uRadius: gl.getUniformLocation(this.earthProg, "uRadius"),
        uTex: gl.getUniformLocation(this.earthProg, "uTex"),
        uDark: gl.getUniformLocation(this.earthProg, "uDark"),
      };
      if (this.lineProg) {
        this.lLoc = {
          aPos: gl.getAttribLocation(this.lineProg, "aPos"),
          uSinY: gl.getUniformLocation(this.lineProg, "uSinY"),
          uCosY: gl.getUniformLocation(this.lineProg, "uCosY"),
          uSinP: gl.getUniformLocation(this.lineProg, "uSinP"),
          uCosP: gl.getUniformLocation(this.lineProg, "uCosP"),
          uCenter: gl.getUniformLocation(this.lineProg, "uCenter"),
          uViewport: gl.getUniformLocation(this.lineProg, "uViewport"),
          uRadius: gl.getUniformLocation(this.lineProg, "uRadius"),
          uColor: gl.getUniformLocation(this.lineProg, "uColor"),
        };
      }
      if (this.auroraProg) {
        this.aLoc = {
          aPos: gl.getAttribLocation(this.auroraProg, "aPos"),
          aUV: gl.getAttribLocation(this.auroraProg, "aUV"),
          uSinY: gl.getUniformLocation(this.auroraProg, "uSinY"),
          uCosY: gl.getUniformLocation(this.auroraProg, "uCosY"),
          uSinP: gl.getUniformLocation(this.auroraProg, "uSinP"),
          uCosP: gl.getUniformLocation(this.auroraProg, "uCosP"),
          uCenter: gl.getUniformLocation(this.auroraProg, "uCenter"),
          uViewport: gl.getUniformLocation(this.auroraProg, "uViewport"),
          uRadius: gl.getUniformLocation(this.auroraProg, "uRadius"),
          uTime: gl.getUniformLocation(this.auroraProg, "uTime"),
        };
      }

      this.ready = true;
      return true;
    }

    _buf(target, data) {
      const gl = this.gl;
      const b = gl.createBuffer();
      gl.bindBuffer(target, b);
      gl.bufferData(target, data, gl.STATIC_DRAW);
      return b;
    }

    _createSolidTex(r, g, b) {
      const gl = this.gl;
      const tex = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array([r, g, b, 255]));
      return tex;
    }

    _loadRemoteTex(slot, url) {
      const gl = this.gl;
      const img = new Image();
      img.onload = () => {
        const tex = this.textures[slot];
        gl.bindTexture(gl.TEXTURE_2D, tex);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.REPEAT);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
        if (this.anisoExt) {
          const maxA = gl.getParameter(this.anisoExt.MAX_TEXTURE_MAX_ANISOTROPY_EXT) || 4;
          gl.texParameterf(gl.TEXTURE_2D, this.anisoExt.TEXTURE_MAX_ANISOTROPY_EXT, Math.min(8, maxA));
        }
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, img);
        gl.generateMipmap(gl.TEXTURE_2D);
        this.loaded[slot] = true;
      };
      img.onerror = () => {
        console.warn("[PureIPWebGLGlobe] Failed to load texture:", url);
      };
      img.src = url;
    }

    resize(cw, ch, dpr) {
      if (!this.ready) return;
      if (this.swFallback) {
        this.swFallback.resize(cw, ch, dpr);
        return;
      }
      const w = Math.round(cw * dpr);
      const h = Math.round(ch * dpr);
      if (this.canvas.width !== w || this.canvas.height !== h) {
        this.canvas.width = w;
        this.canvas.height = h;
      }
      this.gl.viewport(0, 0, w, h);
    }

    clear() {
      if (!this.ready) return;
      if (this.swFallback) {
        this.swFallback.clear();
        return;
      }
      const gl = this.gl;
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    }

    render(globeState, cw, ch, now, dark) {
      if (!this.ready) return false;
      if (this.swFallback) {
        return this.swFallback.render(globeState, cw, ch, now, dark);
      }
      const gl = this.gl;
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      gl.enable(gl.DEPTH_TEST);
      gl.depthMask(true);
      gl.disable(gl.BLEND);
      gl.enable(gl.CULL_FACE);
      gl.cullFace(gl.BACK);

      gl.useProgram(this.earthProg);
      gl.uniform1f(this.eLoc.uSinY, globeState.sinY);
      gl.uniform1f(this.eLoc.uCosY, globeState.cosY);
      gl.uniform1f(this.eLoc.uSinP, globeState.sinP);
      gl.uniform1f(this.eLoc.uCosP, globeState.cosP);
      gl.uniform2f(this.eLoc.uCenter, globeState.cx, globeState.cy);
      gl.uniform2f(this.eLoc.uViewport, cw, ch);
      gl.uniform1f(this.eLoc.uRadius, globeState.R);
      gl.uniform1f(this.eLoc.uDark, dark ? 1.0 : 0.0);

      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, dark ? this.textures.dark : this.textures.light);
      gl.uniform1i(this.eLoc.uTex, 0);

      gl.bindBuffer(gl.ARRAY_BUFFER, this.vboPos);
      gl.enableVertexAttribArray(this.eLoc.aPos);
      gl.vertexAttribPointer(this.eLoc.aPos, 3, gl.FLOAT, false, 0, 0);

      if (this.eLoc.aNorm >= 0) {
        gl.bindBuffer(gl.ARRAY_BUFFER, this.vboNorm);
        gl.enableVertexAttribArray(this.eLoc.aNorm);
        gl.vertexAttribPointer(this.eLoc.aNorm, 3, gl.FLOAT, false, 0, 0);
      }

      if (this.eLoc.aUV >= 0) {
        gl.bindBuffer(gl.ARRAY_BUFFER, this.vboUV);
        gl.enableVertexAttribArray(this.eLoc.aUV);
        gl.vertexAttribPointer(this.eLoc.aUV, 2, gl.FLOAT, false, 0, 0);
      }

      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.iboSphere);
      gl.drawElements(gl.TRIANGLES, this.sphereCount, gl.UNSIGNED_SHORT, 0);

      if (this.lineProg) {
        gl.enable(gl.BLEND);
        gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
        gl.depthMask(false);
        gl.useProgram(this.lineProg);
        gl.uniform1f(this.lLoc.uSinY, globeState.sinY);
        gl.uniform1f(this.lLoc.uCosY, globeState.cosY);
        gl.uniform1f(this.lLoc.uSinP, globeState.sinP);
        gl.uniform1f(this.lLoc.uCosP, globeState.cosP);
        gl.uniform2f(this.lLoc.uCenter, globeState.cx, globeState.cy);
        gl.uniform2f(this.lLoc.uViewport, cw, ch);
        gl.uniform1f(this.lLoc.uRadius, globeState.R);
        if (dark) gl.uniform4f(this.lLoc.uColor, 0.35, 0.72, 0.98, 0.14);
        else gl.uniform4f(this.lLoc.uColor, 0.12, 0.25, 0.55, 0.12);

        gl.bindBuffer(gl.ARRAY_BUFFER, this.vboGrat);
        gl.enableVertexAttribArray(this.lLoc.aPos);
        gl.vertexAttribPointer(this.lLoc.aPos, 3, gl.FLOAT, false, 0, 0);
        gl.drawArrays(gl.LINES, 0, this.gratCount);
      }

      if (dark && this.auroraProg) {
        gl.disable(gl.CULL_FACE);
        gl.blendFunc(gl.SRC_ALPHA, gl.ONE);
        gl.useProgram(this.auroraProg);
        gl.uniform1f(this.aLoc.uSinY, globeState.sinY);
        gl.uniform1f(this.aLoc.uCosY, globeState.cosY);
        gl.uniform1f(this.aLoc.uSinP, globeState.sinP);
        gl.uniform1f(this.aLoc.uCosP, globeState.cosP);
        gl.uniform2f(this.aLoc.uCenter, globeState.cx, globeState.cy);
        gl.uniform2f(this.aLoc.uViewport, cw, ch);
        gl.uniform1f(this.aLoc.uRadius, globeState.R);
        gl.uniform1f(this.aLoc.uTime, now * 0.001);

        gl.bindBuffer(gl.ARRAY_BUFFER, this.vboAuPos);
        gl.enableVertexAttribArray(this.aLoc.aPos);
        gl.vertexAttribPointer(this.aLoc.aPos, 3, gl.FLOAT, false, 0, 0);

        gl.bindBuffer(gl.ARRAY_BUFFER, this.vboAuUV);
        gl.enableVertexAttribArray(this.aLoc.aUV);
        gl.vertexAttribPointer(this.aLoc.aUV, 2, gl.FLOAT, false, 0, 0);

        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.iboAurora);
        gl.drawElements(gl.TRIANGLES, this.auroraCount, gl.UNSIGNED_SHORT, 0);
      }
      gl.depthMask(true);
      return true;
    }
  }

  global.PureIPWebGLGlobe = new WebGLNightEarth();
})(window);
