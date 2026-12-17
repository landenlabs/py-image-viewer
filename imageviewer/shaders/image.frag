#version 410 core
// Draws one image texture (premultiplied RGBA, row 0 = top) with a choice of
// interpolation, then applies colour adjustments.  Output is premultiplied.
in vec2 vUV;
out vec4 fragColor;

uniform sampler2D uTex;
uniform int   uFilter;       // 0 nearest, 1 bilinear (+ mipmaps), 2 bicubic (Catmull-Rom)
uniform float uScale;        // screen pixels per image pixel (minification < 1)

// Colour adjustments - identity values leave the image untouched.
uniform float uBrightness;   // added, -1 .. 1           (identity 0)
uniform float uContrast;     // factor around 0.5        (identity 1)
uniform float uSaturation;   // 0 = grey, 1 = unchanged  (identity 1)
uniform float uGamma;        // output = c^(1/gamma)     (identity 1)

vec4 texel(ivec2 p) {
    ivec2 sz = textureSize(uTex, 0);
    return texelFetch(uTex, clamp(p, ivec2(0), sz - 1), 0);
}

vec4 catmullRom(float t) {
    float t2 = t * t, t3 = t2 * t;
    return 0.5 * vec4(-t3 + 2.0 * t2 - t, 3.0 * t3 - 5.0 * t2 + 2.0,
                      -3.0 * t3 + 4.0 * t2 + t, t3 - t2);
}

vec4 bicubic(vec2 uv) {
    vec2 pos = uv * vec2(textureSize(uTex, 0)) - 0.5;
    vec2 f = fract(pos);
    ivec2 base = ivec2(floor(pos)) - 1;
    vec4 wx = catmullRom(f.x), wy = catmullRom(f.y);
    vec4 sum = vec4(0.0);
    for (int j = 0; j < 4; ++j) {
        vec4 row = texel(base + ivec2(0, j)) * wx.x + texel(base + ivec2(1, j)) * wx.y
                 + texel(base + ivec2(2, j)) * wx.z + texel(base + ivec2(3, j)) * wx.w;
        sum += row * wy[j];
    }
    // Catmull-Rom overshoots; keep the result a valid premultiplied colour.
    sum.a = clamp(sum.a, 0.0, 1.0);
    sum.rgb = clamp(sum.rgb, 0.0, sum.a);
    return sum;
}

vec4 sampleImage(vec2 uv) {
    if (uFilter == 0)
        return texel(ivec2(floor(uv * vec2(textureSize(uTex, 0)))));
    if (uFilter == 2 && uScale >= 1.0)
        return bicubic(uv);
    return texture(uTex, uv);    // hardware bilinear / trilinear when shrinking
}

vec4 adjust(vec4 c) {
    if (uBrightness == 0.0 && uContrast == 1.0 && uSaturation == 1.0 && uGamma == 1.0)
        return c;
    if (c.a <= 0.0)
        return c;
    vec3 rgb = c.rgb / c.a;                                   // un-premultiply
    rgb = (rgb - 0.5) * uContrast + 0.5 + uBrightness;
    float luma = dot(rgb, vec3(0.2126, 0.7152, 0.0722));
    rgb = mix(vec3(luma), rgb, uSaturation);
    rgb = pow(clamp(rgb, 0.0, 1.0), vec3(1.0 / max(uGamma, 0.01)));
    return vec4(rgb * c.a, c.a);
}

void main() {
    fragColor = adjust(sampleImage(vUV));
}
