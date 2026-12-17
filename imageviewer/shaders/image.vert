#version 410 core
// Full-image quad. uRect = x0, y0 (top), x1, y1 (bottom) in NDC.
uniform vec4 uRect;
out vec2 vUV;                // 0,0 = top-left of the image
void main() {
    vec2 c = vec2(float(gl_VertexID & 1), float(gl_VertexID >> 1));
    vUV = c;
    gl_Position = vec4(mix(uRect.x, uRect.z, c.x), mix(uRect.y, uRect.w, c.y), 0.0, 1.0);
}
