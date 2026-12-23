fn main() {
    let mut total: i64 = 0;
    for i in 0..200_000i64 {
        let s = format!("item-{}", i);
        total += s.len() as i64;
    }
    println!("{}", total);
}
