//! Single-stroke lettering for the physical connector legend. A 180 um
//! round tool gives diagonals a continuous stroke without changing the
//! reserved 660 x 1100 um character box. Coordinates are x,y digit pairs,
//! read from the top left. A space lifts the pen.
use super::*;

const PEN: i32 = 180;

pub(super) fn paths(c: char) -> Option<&'static str> {
    Some(match c {
        '0' => "100107183847413010 0642",
        '1' => "022028 0848",
        '2' => "0110304143070848",
        '3' => "004024344547381807",
        '4' => "300545 3038",
        '5' => "400004344547381807",
        '6' => "413010010718384745341404",
        '7' => "004018",
        '8' => "100103143443413010 1405071838474534",
        '9' => "031434434130100103 4347381807",
        'A' => "0803204348 0545",
        'B' => "08003041433404 3445473808",
        'C' => "4130100107183847",
        'D' => "08002042462808",
        'E' => "40000848 0434",
        'F' => "080040 0434",
        'G' => "41301001071838474424",
        'H' => "0008 0444 4048",
        'I' => "0040 2028 0848",
        'J' => "1040 3037281807",
        'K' => "0008 0440 1348",
        'L' => "000848",
        'M' => "0800244048",
        'N' => "08004840",
        'O' => "20020628464220",
        'P' => "08003041433404",
        'Q' => "20020628464220 2648",
        'R' => "08003041433404 2448",
        'S' => "413010010214344547381807",
        'T' => "0040 2028",
        'U' => "000718384740",
        'V' => "0003284340",
        'W' => "0008244840",
        'X' => "0048 4008",
        'Y' => "002440 2428",
        'Z' => "00400848",
        ' ' => "",
        '.' => "28",
        '-' => "0444",
        '+' => "0444 2226",
        '/' => "0840",
        '_' => "0848",
        _ => return None,
    })
}

pub(super) fn draw(film: &mut Film, c: char, top_left: Pt, angle: i32) -> Res<()> {
    for path in paths(c).ok_or("E_SILK glyph")?.split_ascii_whitespace() {
        let mut pts = path.as_bytes().as_chunks::<2>().0.iter().map(|p| {
            let v = Pt(
                120 * i32::from(p[0] - b'0') - 20,
                20 - 115 * i32::from(p[1] - b'0'),
            );
            top_left.plus(v.rotate(angle))
        });
        let mut from = pts.next().ok_or("E_SILK blank path")?;
        if pts.len() == 0 {
            film.disc(from, PEN);
        }
        for to in pts {
            film.plot(false, Pt(PEN, PEN), from, Some(to));
            from = to;
        }
    }
    Ok(())
}

pub(super) fn rule(film: &mut Film, from: Pt, width: i32) {
    let a = from.plus(Pt(-20, 0));
    film.plot(false, Pt(PEN, PEN), a, Some(a.plus(Pt(width - PEN, 0))));
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn all_strokes_are_distinct_inside_their_cells() {
        let mut glyphs = Set::new();
        for c in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ .-+/_".chars() {
            let strokes = paths(c).unwrap();
            assert!(glyphs.insert(strokes));
            assert_eq!(strokes.is_empty(), c == ' ');
            for line in strokes.split_whitespace() {
                assert!(line.len() >= 2 && line.len() % 2 == 0);
                assert!(
                    line.as_bytes()
                        .as_chunks::<2>()
                        .0
                        .iter()
                        .all(|p| (b'0'..=b'4').contains(&p[0]) && (b'0'..=b'8').contains(&p[1]))
                );
            }
            let mut ink = Film::new();
            for r in [0, 90] {
                draw(&mut ink, c, Pt(3000, 3000), r).unwrap();
            }
        }
    }
}
