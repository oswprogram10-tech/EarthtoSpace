"""GLSL #version 330 core shaders: per-region state in a 2D float texture (texelFetch) & instancing.

The state used to live in a GL_TEXTURE_BUFFER, but ModernGL 5.x has no buffer_texture(), so the GPU
path never started (Alpha Test 1 D04). A 2-column RGBA32F texture (one row per region) is core GL 3.3
and works with every ModernGL 5.x release.
"""

LINE_VERTEX_SHADER = """
#version 330 core
layout(location = 0) in vec2 in_pos;
layout(location = 1) in vec4 in_color;
out vec4 v_color;
void main() {
    gl_Position = vec4(in_pos, 0.0, 1.0);
    v_color = in_color;
}
"""

LINE_FRAGMENT_SHADER = """
#version 330 core
in vec4 v_color;
out vec4 f_color;
void main() {
    f_color = v_color;
}
"""

NODE_VERTEX_SHADER = """
#version 330 core
layout(location = 0) in vec2 in_quad;
layout(location = 1) in vec2 in_center_ndc;
layout(location = 2) in float in_radius_ndc;
layout(location = 3) in int in_region_idx;

uniform sampler2D u_state_tex;  // width 2, height = region count
uniform vec2 u_aspect_scale;
uniform int u_lens_mode;
uniform int u_selected_idx;

out vec2 v_uv;
out vec4 v_color;
out float v_alert;
out float v_explored;
out float v_selected;

void main() {
    v_uv = in_quad;
    vec2 scaled = in_quad * in_radius_ndc * u_aspect_scale;
    gl_Position = vec4(in_center_ndc + scaled, 0.0, 1.0);

    // One row per region:
    // column 0: base_rgba (political color)
    // column 1: (launch_eff, ls_health, resources, flags_packed)
    vec4 base_rgba = texelFetch(u_state_tex, ivec2(0, in_region_idx), 0);
    vec4 meta = texelFetch(u_state_tex, ivec2(1, in_region_idx), 0);
    int flags = int(meta.w + 0.5);
    v_explored = float((flags & 1) != 0 ? 1 : 0);
    v_alert = float((flags & 2) != 0 ? 1 : 0);
    v_selected = float(in_region_idx == u_selected_idx ? 1 : 0);

    if (v_explored < 0.5) {
        v_color = vec4(0.32, 0.38, 0.48, 0.78);
    } else if (u_lens_mode == 1) {
        // Latitude launch efficiency lens (low=slate, high=amber/cyan)
        float t = clamp(meta.x, 0.0, 1.0);
        v_color = mix(vec4(0.22, 0.35, 0.55, 1.0), vec4(0.98, 0.75, 0.14, 1.0), t);
    } else if (u_lens_mode == 2) {
        // Life-support health lens (deficit=red, healthy=emerald)
        float h = clamp(meta.y, 0.0, 1.0);
        v_color = mix(vec4(0.94, 0.27, 0.27, 1.0), vec4(0.06, 0.73, 0.51, 1.0), h);
    } else if (u_lens_mode == 3) {
        // Space resources lens
        float r = clamp(meta.z, 0.0, 1.0);
        v_color = mix(vec4(0.18, 0.28, 0.44, 1.0), vec4(0.22, 0.74, 0.97, 1.0), r);
    } else {
        v_color = base_rgba;
    }
}
"""

NODE_FRAGMENT_SHADER = """
#version 330 core
in vec2 v_uv;
in vec4 v_color;
in float v_alert;
in float v_explored;
in float v_selected;
out vec4 f_color;

void main() {
    float dist = length(v_uv);
    if (dist > 1.0) {
        discard;
    }
    vec3 col = v_color.rgb;
    // Outer ring highlight
    if (dist > 0.78) {
        if (v_selected > 0.5) {
            col = vec3(1.0, 0.95, 0.65);
        } else if (v_alert > 0.5) {
            col = vec3(0.98, 0.28, 0.28);
        } else if (v_explored < 0.5) {
            col = vec3(0.55, 0.62, 0.74);
        } else {
            col = mix(col, vec3(0.85, 0.95, 1.0), 0.45);
        }
    } else {
        // Subtle radial shading inside node
        col *= (1.08 - 0.28 * dist);
    }
    float alpha = smoothstep(1.0, 0.92, dist) * v_color.a;
    f_color = vec4(col, alpha);
}
"""
