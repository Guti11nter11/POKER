//! Torneo: las fichas no valen lo mismo que el premio.
//!
//! Cerca de cobrar, quedarse sin fichas cuesta más de lo que da doblarlas. Se usa el modelo de premios
//! clásico de los libros de torneo (ICM, el de Malmuth y Harville): la probabilidad de acabar en cada puesto
//! sale de las fichas de cada uno. Como de un torneo grande solo se ven las fichas de tu mesa, los demás
//! jugadores se suponen todos con la media de tu mesa. Cobra el 10 % de los inscritos y el premio crece hacia
//! el primero, como en casi todos los torneos; lo que importa es el reparto, no la cantidad.

use serde::{Deserialize, Serialize};

/// Lo que se sabe del torneo: cuántos quedan y cuántos cobran.
#[derive(Clone, Copy, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Prizes {
    pub left: u32,
    pub paid: u32,
}

/// Cuánto baja el premio de un puesto al siguiente: el primero cobra unas 15 veces lo del último pagado
/// cuando cobran 20.
const STEEP: f32 = 0.9;

impl Prizes {
    /// Premio esperado con `me` fichas si los demás que quedan tienen `others` cada uno. En una escala
    /// cualquiera: solo se comparan valores entre sí.
    pub fn value(&self, me: f32, others: f32) -> f32 {
        let n = self.left.max(1) as usize;
        let paid = (self.paid.max(1) as usize).min(n);
        if me <= 0.0 {
            // Quedarse sin fichas es acabar en el puesto de los que quedan: dentro de premios, se cobra.
            return if n <= paid { (n as f32).powf(-STEEP) } else { 0.0 };
        }
        if n == 1 {
            return 1.0;
        }
        // Harville con rivales iguales: en cada puesto, desde el primero, gana el héroe con probabilidad
        // proporcional a sus fichas, o uno de los que quedan.
        let mut alive = 1.0f32;
        let mut value = 0.0;
        for k in 0..paid {
            let rest = (n - 1 - k) as f32 * others;
            let here = me / (me + rest);
            value += alive * here * ((k + 1) as f32).powf(-STEEP);
            alive *= 1.0 - here;
        }
        value
    }

    /// Pasa lo que gana o pierde el héroe en fichas a «fichas de premio»: lo mismo en botes pequeños, pero
    /// perder mucho cuenta más que ganar mucho. `me` son sus fichas ahora y `others` la media de los demás.
    pub fn curve(&self, me: f32, others: f32) -> Curve {
        let h = (0.02 * me).max(1.0);
        let base = self.value(me, others);
        let mut c = Curve { prizes: *self, me, others, base, slope: 1.0 };
        let low = h.min(me);
        c.slope = ((c.after(h) - c.after(-low)) / (h + low)).max(1e-12);
        c
    }
}

/// El cambio de fichas de una mano, contado en premio.
#[derive(Clone, Copy, Debug)]
pub struct Curve {
    prizes: Prizes,
    me: f32,
    others: f32,
    base: f32,
    slope: f32,
}

impl Curve {
    pub fn map(&self, change: f32) -> f32 {
        (self.after(change) - self.base) / self.slope
    }

    /// Lo que gana el héroe sale de los demás, y lo que pierde va a ellos.
    fn after(&self, change: f32) -> f32 {
        let rivals = self.prizes.left.saturating_sub(1).max(1) as f32;
        self.prizes.value(self.me + change, (self.others - change / rivals).max(1e-3))
    }

    /// Cuánto más duele perder `amount` fichas de lo que alegra ganarlas: 1 si da igual.
    pub fn risk(&self, amount: f32) -> f32 {
        let lose = -self.map(-amount.min(self.me));
        let win = self.map(amount);
        if win <= 0.0 { 1.0 } else { lose / win }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn far_from_the_money_chips_are_chips() {
        let c = Prizes { left: 194, paid: 20 }.curve(1400.0, 1400.0);
        assert!((c.risk(1400.0) - 1.0).abs() < 0.15, "{}", c.risk(1400.0));
        assert!((c.map(100.0) - 100.0).abs() < 3.0);
    }

    #[test]
    fn near_the_money_losing_everything_hurts_more() {
        let c = Prizes { left: 22, paid: 20 }.curve(1400.0, 1400.0);
        assert!(c.risk(1400.0) > 1.7, "{}", c.risk(1400.0));
        assert!(c.map(-1400.0) < -1400.0 * 1.2);
    }

    #[test]
    fn heads_up_it_is_all_the_same() {
        let c = Prizes { left: 2, paid: 3 }.curve(1400.0, 1400.0);
        assert!((c.risk(1400.0) - 1.0).abs() < 0.02, "{}", c.risk(1400.0));
    }

    #[test]
    fn busting_is_worth_nothing() {
        let p = Prizes { left: 30, paid: 3 };
        assert_eq!(p.value(0.0, 1000.0), 0.0);
        assert!(p.value(3000.0, 1000.0) > p.value(1000.0, 1000.0));
    }
}
