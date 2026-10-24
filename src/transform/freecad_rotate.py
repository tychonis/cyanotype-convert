import math


def quat_mul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b

    return (
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
        aw * bw - ax * bx - ay * by - az * bz,
    )


def rotate_vector(q, v):
    x, y, z, w = q
    vx, vy, vz = v

    # q * (v, 0) * inverse(q)
    qv = quat_mul(q, (vx, vy, vz, 0.0))
    result = quat_mul(qv, (-x, -y, -z, w))
    return result[:3]


FRAME_ROTATION = (
    -math.sqrt(0.5),
    0.0,
    0.0,
    math.sqrt(0.5),
)


def rotate_placement(placement):
    q = tuple(placement[:4])
    t = tuple(placement[4:7])

    # Global/frame rotation: q' = R * q
    converted_q = quat_mul(FRAME_ROTATION, q)
    converted_t = rotate_vector(FRAME_ROTATION, t)

    return [*converted_q, *converted_t]
