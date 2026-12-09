//! Smolder, reviewed for patch 16.23.
//!
//! Dragon Practice is the kit: a stack for every champion an ability hits and
//! for every minion or monster Super Scorcher Breath kills, kept for the whole
//! game. A fight starts from the stacks a Smolder holds at its level (the
//! kit's `gen.P.stacksByLevel`, measured from kill recaps: the sources state
//! none) and gains one for each hit on the target: Q, W (its first hit), E
//! (once a cast) and R. The stacks add magic damage to every basic ability,
//! set how many bolts E fires and, from 225, give each Super Scorcher Breath
//! a burn that lets any of Smolder's damage execute. Its other tiers (an
//! explosion around the target at 25, bolts behind it at 125) hit other
//! enemies only: Q hits each enemy once a cast.
//!
//! Super Scorcher Breath is an attack in all but name: it applies on-hit
//! effects and triggers on-attack effects, so its hit carries what the build
//! hangs on an attack (Spellblade, primed by its own cast; Kraken Slayer,
//! Guinsoo's Rageblade, Energized, Eclipse, Hullbreaker, Yun Tal Wildarrows,
//! Navori Flickerblade), and its cast time is Smolder's windup. Critical
//! strike chance and damage scale its fireball and the Q and E riders as a
//! fixed multiplier, never a roll.
//!
//! The rotation: MMOOOMMMM! opens when the ult is up (0.75 s of cast time,
//! the wave 1 s after the cast begins). Attacks come first and every cast is
//! woven in behind them: Q and W go out on cooldown, and E's 1.25 s flight,
//! in which Smolder cannot attack, goes out right after an attack when no
//! other cast comes up during it and its bolts outdeal the attacks it costs.

use crate::fight::{shave, Driver, Engine, Events, Kind, St};
use crate::fx::*;
use crate::kit::Kit;
use crate::num::*;
use crate::sheet::Sheet;

/// At one instant damage lands before casts go out: the burns' ticks, the
/// wave, a bolt, then Achooo! and Flap, Flap, Flap.
const EV_BURN: u8 = 0;
const EV_R_WAVE: u8 = 1;
const EV_E_BOLT: u8 = 2;
const EV_W_CAST: u8 = 3;
const EV_E_CAST: u8 = 4;

/// A hair of tolerance where two times reached along different sums meet (the
/// next attack, a period after the last, seen from the last).
const EPS: f64 = 1e-9;

/// Burns that can tick at once. Each lasts 3 s, so filling these takes a
/// Super Scorcher Breath every 0.4 s, which no build's haste comes near.
const BURNS: usize = 8;

/// One Super Scorcher Breath's burn: its true damage a tick, before Spear of
/// Shojin, when the next tick lands, and how many are left.
#[derive(Clone, Copy, Debug, PartialEq)]
struct QBurn {
    tick: f64,
    next: f64,
    left: i64,
}

const NO_BURN: QBurn = QBurn { tick: 0.0, next: INF, left: 0 };

#[derive(Clone, Debug, PartialEq)]
pub struct GenDriver {
    ranks: Ranks,
    level: i64,
    attack_range: f64,
    base_as: f64,
    /// Dragon Practice's magic damage a stack on each ability's hit, the crit
    /// multipliers of the Q and E riders included.
    q_rider: f64,
    w_rider: f64,
    e_rider: f64,
    /// The fireball, its crit multiplier included.
    q_amt: f64,
    q_cd: f64,
    /// The cast time at base attack speed: the windup, which attack speed
    /// shortens.
    q_cast_base: f64,
    tier3: f64,
    /// The burn's share of the target's maximum health from bonus AD, and
    /// from each stack.
    burn_ad: f64,
    burn_stack: f64,
    burn_ticks: i64,
    burn_tick_s: f64,
    execute_frac: f64,
    w_glob: f64,
    w_expl: f64,
    w_cd: f64,
    w_cast: f64,
    e_bolt: f64,
    e_cd: f64,
    e_flight: f64,
    e_bolts_base: f64,
    e_bolts_per_stack: f64,
    /// The wave at its center.
    r_amt: f64,
    r_cast: f64,
    r_delay: f64,
    src_p: SourceId,
    src_w_expl: SourceId,
    src_burn: SourceId,
    src_execute: SourceId,
    s: State,
    s0: State,
}

/// Everything a fight moves.
#[derive(Clone, Copy, Debug, PartialEq)]
struct State {
    /// The cast (or E's flight) in progress ends here: no other cast and no
    /// attack before it.
    busy_until: f64,
    stacks: f64,
    w_ready: f64,
    e_ready: f64,
    /// E's flight: when it began, the bolts it fires, how many have.
    e_start: f64,
    e_bolts: i64,
    e_fired: i64,
    /// When MMOOOMMMM!'s wave lands (INF: none on the way).
    r_wave_at: f64,
    burns: [QBurn; BURNS],
    /// Super Scorcher Breath's hits so far: Terminus alternates them.
    q_hits: i64,
    /// Seconds between attacks as of the last one: what casts weigh their
    /// timing with between attacks.
    period: f64,
}

impl GenDriver {
    /// The earliest a cast readied at `ready` can start: not before now, and
    /// not inside another cast.
    fn castable_at(&self, e: &Engine, ready: f64) -> f64 {
        pymax(pymax(ready, e.st.t), self.s.busy_until)
    }

    /// A cast with a cast time just started: no other cast and no attack
    /// until it ends (an attack already due later keeps its time).
    fn busy_for(&mut self, e: &mut Engine, cast_s: f64) {
        self.s.busy_until = e.st.t + cast_s;
        e.st.next_attack = pymax(e.st.next_attack, self.s.busy_until);
    }

    /// Attacks come first: a cast started at `c` that would hold up the next
    /// attack waits for that attack to land (the loop asks again right after).
    fn waits_for_attack(&self, e: &Engine, c: f64, cast_s: f64) -> bool {
        c + cast_s > e.st.next_attack
    }

    fn w_at(&self, e: &Engine) -> f64 {
        if self.ranks.w == 0 {
            return INF;
        }
        let c = self.castable_at(e, self.s.w_ready);
        if self.waits_for_attack(e, c, self.w_cast) {
            return INF;
        }
        c
    }

    /// Flap, Flap, Flap goes out right after an attack, when neither Q nor W
    /// comes up during the flight, and when its bolts outdeal the attacks the
    /// flight costs. The flight pushes the attacks back by however much of it
    /// runs past the next one, which is least right after an attack: until
    /// one lands it waits, unless the whole flight fits before the next.
    fn e_at(&self, e: &Engine) -> f64 {
        if self.ranks.e == 0 {
            return INF;
        }
        let c = self.castable_at(e, self.s.e_ready);
        let end = c + self.e_flight;
        let next = e.st.next_attack;
        let right_after = next - c >= self.s.period - EPS;
        if !right_after && next < end {
            return INF;
        }
        if (self.ranks.q > 0 && e.st.q_ready < end) || (self.ranks.w > 0 && self.s.w_ready < end) {
            return INF;
        }
        if !self.e_pays(e, c) {
            return INF;
        }
        c
    }

    fn e_bolts_for(&self, stacks: f64) -> i64 {
        (self.e_bolts_base + (self.e_bolts_per_stack * stacks).floor()) as i64
    }

    fn next_bolt(&self) -> f64 {
        if self.s.e_fired >= self.s.e_bolts {
            return INF;
        }
        self.s.e_start + self.s.e_fired as f64 * self.e_flight / self.s.e_bolts as f64
    }

    fn next_burn(&self) -> f64 {
        let mut t = INF;
        for b in &self.s.burns {
            if b.left > 0 {
                t = pymin(t, b.next);
            }
        }
        t
    }

    fn burning(&self) -> bool {
        self.s.burns.iter().any(|b| b.left > 0)
    }

    // ---- what E weighs: its bolts against the attacks it costs ----------

    /// What a hit of `dtype` keeps after the target's resistances and the
    /// build's penetration (the shreds a fight builds up left out: this only
    /// weighs E's bolts against attacks, which meet the same armor).
    fn kept(&self, e: &Engine, dtype: DType) -> f64 {
        let sh = e.p.sheet;
        match dtype {
            DType::Physical => resist_mult(eff_resist(e.target_armor, 0.0, 0.0, sh.armor_pen_pct,
                                                      sh.lethality)),
            DType::Magic => resist_mult(eff_resist(e.target_mr, 0.0, 0.0, sh.magic_pen_pct,
                                                   sh.magic_pen_flat)),
            DType::True => 1.0,
        }
    }

    /// One attack and its on-hit damage, after resistances.
    fn attack_worth(&self, e: &Engine) -> f64 {
        let sh = e.p.sheet;
        let fx = e.p.fx;
        let crit_ev = 1.0 + sh.crit_chance / 100.0 * (sh.crit_damage / 100.0 - 1.0);
        let mut worth = e.p.ad * crit_ev * self.kept(e, DType::Physical);
        for oh in &fx.onhit {
            let mut amt = oh.base + oh.ap_ratio * sh.ap + oh.bonus_ad_ratio * sh.ad_bonus
                + oh.max_mana_pct / 100.0 * sh.mana;
            if let Some((_, rng)) = oh.self_max_hp_pct {
                amt += rng / 100.0 * sh.hp;
            }
            worth += amt * self.kept(e, oh.dtype);
        }
        for oh in &fx.onhit_current_hp {
            worth += oh.ranged_pct / 100.0 * pymax(e.st.hp, 0.0) * self.kept(e, oh.dtype);
        }
        worth
    }

    /// Whether a flight begun at `c` outdeals the attacks it pushes back: the
    /// attacks move by however much of it runs past the next one.
    fn e_pays(&self, e: &Engine, c: f64) -> bool {
        let stacks = self.s.stacks;
        let n = self.e_bolts_for(stacks) as f64;
        let bolts = n * (self.e_bolt * self.kept(e, DType::Physical)
            + self.e_rider * stacks * self.kept(e, DType::Magic));
        let lost_s = pymax(0.0, c + self.e_flight - pymax(e.st.next_attack, c));
        bolts > lost_s / self.s.period * self.attack_worth(e)
    }

    // ---- damage ----------------------------------------------------------

    /// Dragon Practice's magic damage on an ability's hit: ability damage, so
    /// Spear of Shojin amplifies it, but it comes from the innate, so it
    /// earns Focused Will no stack.
    fn rider(&mut self, e: &mut Engine, amt: f64) {
        if amt <= 0.0 {
            return;
        }
        let focused = e.st.shojin;
        e.deal(amt, DType::Magic, self.src_p, false, true, 1.0);
        e.st.shojin = focused;
    }

    /// Super Scorcher Breath's execute: a burning champion that Smolder's
    /// damage leaves below the threshold dies. `ticking`: the damage was the
    /// burn's own tick, the last one included.
    fn execute(&mut self, e: &mut Engine, ticking: bool) {
        let hp = e.st.hp;
        if hp > 0.0 && (ticking || self.burning()) && hp < self.execute_frac * e.target_hp {
            e.deal(hp, DType::True, self.src_execute, false, false, 1.0);
        }
    }

    /// Tier 3: the hit sets the target on fire, a burn of its own beside any
    /// still ticking.
    fn apply_burn(&mut self, e: &Engine, stacks: f64) {
        let t = e.st.t;
        let frac = self.burn_ad + self.burn_stack * stacks;
        let tick = frac * e.target_hp / self.burn_ticks as f64;
        if let Some(b) = self.s.burns.iter_mut().find(|b| b.left == 0) {
            *b = QBurn { tick, next: t + self.burn_tick_s, left: self.burn_ticks };
        }
    }

    /// The build's on-hit effects, as the engine applies them to an attack.
    fn apply_onhits(&mut self, e: &mut Engine) {
        let sheet = e.p.sheet;
        let fx = e.p.fx;
        for oh in &fx.onhit {
            let mut amt = oh.base + oh.ap_ratio * sheet.ap + oh.bonus_ad_ratio * sheet.ad_bonus
                + oh.max_mana_pct / 100.0 * sheet.mana;
            if let Some((_, rng)) = oh.self_max_hp_pct {
                amt += rng / 100.0 * sheet.hp;
            }
            e.deal(amt, oh.dtype, oh.source, false, false, 1.0);
        }
        for oh in &fx.onhit_current_hp {
            let amt = oh.ranged_pct / 100.0 * pymax(e.st.hp, 0.0);
            e.deal(amt, oh.dtype, SRC_BOTRK, false, false, 1.0);
        }
    }

    /// Super Scorcher Breath's hit: the fireball and the stacks' rider, with
    /// everything the build's items hang on an attack, in the engine's order
    /// for one. The basic attack's own effects (Fiendhunter Bolts' barrage,
    /// Sundered Sky, Umbral Glaive's opener) stay on the attacks.
    fn q_hit(&mut self, e: &mut Engine, stacks: f64) {
        let fx = e.p.fx;
        let sheet = e.p.sheet;
        let s = &fx.s;
        let t = e.st.t;
        if let Some(f) = &s.flurry {
            if t >= e.st.flurry_ready {
                e.st.flurry_until = t + f.duration_s;
                e.st.flurry_ready = t + f.cooldown_s;
            }
            // the on-hit refund: the fireball never critically strikes
            e.st.flurry_ready -= f.refund_on_hit_s;
        }
        let mut phantom_now = false;
        if let Some(p) = &s.phantom {
            if e.st.phantom >= p.stacks_needed {
                phantom_now = true;
                e.st.phantom = 0;
            }
        }
        let mut kraken_now = false;
        if s.kraken.is_some() {
            if e.st.kraken >= 2 {
                kraken_now = true;
                e.st.kraken = 0;
            } else {
                e.st.kraken += 1;
            }
        }
        if let Some(a) = &s.as_stacking {
            e.st.seething = imin(e.st.seething + 1, a.max_stacks);
            if let Some(p) = &s.phantom {
                if !phantom_now && e.st.seething == a.max_stacks {
                    e.st.phantom = imin(e.st.phantom + 1, p.stacks_needed);
                }
            }
        }
        self.s.q_hits += 1;
        if let Some(a) = &s.alt_pen {
            if self.s.q_hits % 2 == 0 {
                e.st.dark = imin(e.st.dark + 1, a.max_stacks);
            }
        }
        e.deal(self.q_amt, DType::Physical, SRC_Q, false, true, 1.0);
        self.rider(e, self.q_rider * stacks);
        self.apply_onhits(e);
        if !fx.energized.is_empty() {
            // an attack's stacks; the movement in between is counted at the
            // next attack, which measures it from the last
            let mut per = 6.0;
            for en in &fx.energized {
                per += en.extra_stacks_per_attack;
            }
            e.st.energize += per;
            if e.st.energize >= 100.0 {
                e.st.energize -= 100.0;
                for en in &fx.energized {
                    e.deal(en.bonus, en.dtype, en.source, false, false, 1.0);
                }
            }
        }
        e.eclipse_hit();
        if let Some(n) = &s.nth_hit_proc {
            if e.st.nth >= n.stacks_needed_ranged {
                e.st.nth = 0;
                let dmg = n.base_ad_ratio_ranged * sheet.ad_base
                    + n.self_max_hp_pct_ranged / 100.0 * sheet.hp;
                e.deal(dmg, n.dtype, SRC_HULLBREAKER, false, false, 1.0);
            } else {
                e.st.nth += 1;
            }
        }
        if e.st.sb_primed {
            if let Some(sb) = &s.spellblade {
                let dmg = sb.base_ad_ratio * sheet.ad_base + sb.ap_ratio * sheet.ap
                    + sb.per_crit_chance_pct * sheet.crit_chance;
                e.deal(dmg, sb.dtype, SRC_SPELLBLADE, false, false, 1.0);
                e.st.sb_primed = false;
                e.st.sb_icd_until = t + sb.icd_s;
                if sb.reapply_onhit {
                    // Dusk and Dawn: the engine lands the second pass later
                    e.queue_onhit_reapply();
                }
            }
        }
        if kraken_now {
            if let Some(k) = &s.kraken {
                let base = k.base_by_level.at(self.level) * k.ranged_mult;
                let frac = k.missing_ranged / 100.0;
                let missing = 1.0 - pymax(e.st.hp, 0.0) / e.target_hp;
                e.deal(base * (1.0 + frac * missing), k.dtype, SRC_KRAKEN, false, false, 1.0);
            }
        }
        if phantom_now {
            e.st.phantom_hits += 1;
            self.apply_onhits(e);
        }
    }
}

impl Driver for GenDriver {
    fn new(kit: &Kit, sheet: &Sheet, level: i64, ranks: Ranks, _prestacked: bool)
        -> Result<Self, String> {
        // critical strike chance times the critical strike damage beyond a
        // normal hit: what the fireball and the riders scale with
        let crit_x = sheet.crit_chance / 100.0 * (sheet.crit_damage / 100.0 - 1.0);
        let burn_dur = kit.num("gen.Q.burnDurationS")?;
        let burn_tick_s = kit.num("gen.Q.burnTickS")?;
        let state = State {
            busy_until: 0.0,
            stacks: kit.at_level("gen.P.stacksByLevel", level)?,
            w_ready: 0.0,
            e_ready: 0.0,
            e_start: 0.0,
            e_bolts: 0,
            e_fired: 0,
            r_wave_at: INF,
            burns: [NO_BURN; BURNS],
            q_hits: 0,
            period: 1.0 / sheet.attack_speed,
        };
        Ok(GenDriver {
            ranks,
            level,
            attack_range: sheet.base_attack_range,
            base_as: sheet.base_as,
            q_rider: kit.num("gen.P.qRiderPerStack")?
                * (1.0 + kit.num("gen.P.qRiderCritRatio")? * crit_x),
            w_rider: kit.num("gen.P.wRiderPerStack")?,
            e_rider: kit.num("gen.P.eRiderPerStack")?
                * (1.0 + kit.num("gen.P.eRiderCritRatio")? * crit_x),
            q_amt: kit.hit("gen.Q.damage", ranks.q, sheet)?
                * (1.0 + kit.num("gen.Q.critRatio")? * crit_x),
            q_cd: kit.at_rank("abilities.Q.cooldownS", ranks.q)?,
            q_cast_base: kit.num("gen.Q.castTimeS")?,
            tier3: kit.num("gen.Q.tier3Stacks")?,
            burn_ad: kit.num("gen.Q.burnBonusAdRatio")? * sheet.ad_bonus,
            burn_stack: kit.num("gen.Q.burnStackRatio")?,
            burn_ticks: (burn_dur / burn_tick_s).round() as i64,
            burn_tick_s,
            execute_frac: kit.num("gen.Q.executePct")? / 100.0,
            w_glob: kit.hit("gen.W.glob", ranks.w, sheet)?,
            w_expl: kit.hit("gen.W.explosion", ranks.w, sheet)?,
            w_cd: kit.at_rank("abilities.W.cooldownS", ranks.w)?,
            w_cast: kit.num("gen.W.castTimeS")?,
            e_bolt: kit.hit("gen.E.bolt", ranks.e, sheet)?,
            e_cd: kit.at_rank("abilities.E.cooldownS", ranks.e)?,
            e_flight: kit.num("gen.E.durationS")?,
            e_bolts_base: kit.num("gen.E.boltsBase")?,
            e_bolts_per_stack: kit.num("gen.E.boltsPerStack")?,
            r_amt: kit.hit("gen.R.damage", ranks.r, sheet)? * kit.num("gen.R.sweetspotMult")?,
            r_cast: kit.num("gen.R.castTimeS")?,
            r_delay: kit.num("gen.R.delayS")?,
            src_p: intern("P"),
            src_w_expl: intern("W explosion"),
            src_burn: intern("Q burn"),
            src_execute: intern("Q execute"),
            s: state,
            s0: state,
        })
    }

    fn reset(&mut self) {
        self.s = self.s0;
    }

    fn ranged(&self) -> bool {
        self.attack_range > MELEE_MAX_RANGE
    }

    fn attack_range(&self) -> f64 {
        self.attack_range
    }

    fn shave_cooldowns(&mut self, st: &mut St, t: f64, factor: f64) {
        shave(&mut st.q_ready, t, factor);
        shave(&mut self.s.w_ready, t, factor);
        shave(&mut self.s.e_ready, t, factor);
    }

    fn after_attack(&mut self, e: &mut Engine) {
        self.execute(e, false);
    }

    fn schedule_attack(&mut self, e: &mut Engine) {
        let b = self.bonus_as(e.st.t);
        let period = e.attack_period(b);
        self.s.period = period;
        e.st.next_attack = e.st.t + period;
    }

    fn q_at(&self, e: &Engine) -> f64 {
        if self.ranks.q == 0 {
            return INF;
        }
        let c = self.castable_at(e, e.st.q_ready);
        if self.waits_for_attack(e, c, self.q_cast_base * self.base_as * self.s.period) {
            return INF;
        }
        c
    }

    fn cast_q(&mut self, e: &mut Engine) {
        let t = e.st.t;
        e.st.q_ready = t + e.basic_cd(self.q_cd);
        // the cast primes Spellblade and the hit spends it, as Mystic Shot does
        e.prime_spellblade();
        // an on-attack effect: Navori Flickerblade shaves the cooldowns, the
        // one just started included
        if let Some(cdr) = e.p.fx.s.navori_cdr {
            self.shave_cooldowns(&mut e.st, t, 1.0 - cdr / 100.0);
        }
        let stacks = self.s.stacks;
        // the burn comes with the hit, so the hit itself can execute
        if stacks >= self.tier3 {
            self.apply_burn(e, stacks);
        }
        self.q_hit(e, stacks);
        e.ability_cast_proc();
        self.s.stacks = stacks + 1.0;
        let b = self.bonus_as(t);
        let cast = self.q_cast_base * self.base_as * e.attack_period(b);
        self.busy_for(e, cast);
        self.execute(e, false);
    }

    fn cast_r(&mut self, e: &mut Engine) {
        if self.ranks.r == 0 {
            return;
        }
        // the opening cast (the engine has primed Spellblade): the wave comes
        // after Smolder's mother appears
        self.s.r_wave_at = e.st.t + self.r_delay;
        self.busy_for(e, self.r_cast);
    }

    fn events(&self, e: &Engine, out: &mut Events) -> usize {
        let mut n = 0;
        let burn = self.next_burn();
        if burn != INF {
            out[n] = (burn, Kind::Ev(EV_BURN));
            n += 1;
        }
        if self.s.r_wave_at != INF {
            out[n] = (self.s.r_wave_at, Kind::Ev(EV_R_WAVE));
            n += 1;
        }
        let bolt = self.next_bolt();
        if bolt != INF {
            out[n] = (bolt, Kind::Ev(EV_E_BOLT));
            n += 1;
        }
        let w = self.w_at(e);
        if w != INF {
            out[n] = (w, Kind::Ev(EV_W_CAST));
            n += 1;
        }
        let ec = self.e_at(e);
        if ec != INF {
            out[n] = (ec, Kind::Ev(EV_E_CAST));
            n += 1;
        }
        n
    }

    fn on_event(&mut self, e: &mut Engine, kind: Kind) {
        let t = e.st.t;
        match kind {
            Kind::Ev(EV_BURN) => {
                // proc damage: Spear of Shojin amplifies it (it is not an
                // item's) but only ability damage earns its stacks
                let amp = match &e.p.fx.s.ability_amp_stacking {
                    Some(x) => 1.0 + x.pct_per_stack / 100.0 * e.st.shojin as f64,
                    None => 1.0,
                };
                for i in 0..BURNS {
                    let b = self.s.burns[i];
                    if b.left > 0 && b.next <= t {
                        e.deal(b.tick * amp, DType::True, self.src_burn, false, false, 1.0);
                        let left = b.left - 1;
                        self.s.burns[i].left = left;
                        self.s.burns[i].next = if left > 0 { b.next + self.burn_tick_s } else { INF };
                        self.execute(e, true);
                    }
                }
            }
            Kind::Ev(EV_R_WAVE) => {
                self.s.r_wave_at = INF;
                e.deal(self.r_amt, DType::Physical, SRC_R, false, true, 1.0);
                e.ability_cast_proc();
                e.eclipse_hit();
                e.ult_hatefog();
                self.s.stacks += 1.0;
                self.execute(e, false);
            }
            Kind::Ev(EV_E_BOLT) => {
                let stacks = self.s.stacks;
                e.deal(self.e_bolt, DType::Physical, SRC_E, false, true, 1.0);
                self.rider(e, self.e_rider * stacks);
                if self.s.e_fired == 0 {
                    // one cast: Muramana and Eclipse once, and one stack
                    e.ability_cast_proc();
                    e.eclipse_hit();
                    self.s.stacks = stacks + 1.0;
                }
                self.s.e_fired += 1;
                self.execute(e, false);
            }
            Kind::Ev(EV_W_CAST) => {
                self.s.w_ready = t + e.basic_cd(self.w_cd);
                // the glob's hit earns the stack; the explosion it sets off
                // carries the rider
                e.deal(self.w_glob, DType::Physical, SRC_W, false, true, 1.0);
                self.s.stacks += 1.0;
                e.deal(self.w_expl, DType::Physical, self.src_w_expl, false, true, 1.0);
                self.rider(e, self.w_rider * self.s.stacks);
                e.ability_cast_proc();
                e.eclipse_hit();
                e.prime_spellblade();
                self.busy_for(e, self.w_cast);
                self.execute(e, false);
            }
            Kind::Ev(EV_E_CAST) => {
                // no cast time, but a flight: no attack, and any other cast
                // would end it
                self.s.e_ready = t + e.basic_cd(self.e_cd);
                e.prime_spellblade();
                self.s.e_start = t;
                self.s.e_bolts = self.e_bolts_for(self.s.stacks);
                self.s.e_fired = 0;
                self.busy_for(e, self.e_flight);
            }
            other => panic!("unhandled event {other:?}"),
        }
    }
}
