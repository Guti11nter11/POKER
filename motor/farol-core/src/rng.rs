//! Generador pseudoaleatorio pequeño y rápido (xoshiro256++), sin dependencias.
//!
//! No es criptográfico: sirve para simular y entrenar. Las mesas reales barajan
//! con una semilla que da el sistema operativo (ver la capa de API).

#[derive(Clone, Debug)]
pub struct Rng([u64; 4]);

impl Rng {
    pub fn new(seed: u64) -> Self {
        // splitmix64 reparte bien semillas pequeñas o consecutivas.
        let mut z = seed.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut s = [0u64; 4];
        for x in &mut s {
            z = z.wrapping_add(0x9E37_79B9_7F4A_7C15);
            let mut t = z;
            t = (t ^ (t >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
            t = (t ^ (t >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
            *x = t ^ (t >> 31);
        }
        Rng(s)
    }

    #[inline(always)]
    pub fn next_u64(&mut self) -> u64 {
        let s = &mut self.0;
        let out = s[0].wrapping_add(s[3]).rotate_left(23).wrapping_add(s[0]);
        let t = s[1] << 17;
        s[2] ^= s[0];
        s[3] ^= s[1];
        s[1] ^= s[2];
        s[0] ^= s[3];
        s[2] ^= t;
        s[3] = s[3].rotate_left(45);
        out
    }

    /// Uniforme en [0, 1).
    #[inline(always)]
    pub fn f32(&mut self) -> f32 {
        (self.next_u64() >> 40) as f32 * (1.0 / 16_777_216.0)
    }

    /// Entero uniforme en [0, n).
    #[inline(always)]
    pub fn below(&mut self, n: u32) -> u32 {
        (((self.next_u64() >> 32) * n as u64) >> 32) as u32
    }

    /// Normal estándar (Box-Muller).
    pub fn normal(&mut self) -> f32 {
        let u = (1.0 - self.f32()).max(1e-9);
        let v = self.f32();
        (-2.0 * u.ln()).sqrt() * (std::f32::consts::TAU * v).cos()
    }

    /// Reparte `n` cartas distintas que no estén en `dead`, y las añade a `out`.
    #[inline]
    pub fn deal(&mut self, dead: &mut u64, out: &mut [u8]) {
        for slot in out.iter_mut() {
            loop {
                let c = self.below(52) as u8;
                if *dead >> c & 1 == 0 {
                    *dead |= 1 << c;
                    *slot = c;
                    break;
                }
            }
        }
    }
}
