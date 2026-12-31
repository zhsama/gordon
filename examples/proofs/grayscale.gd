/// Convert packed 0xAARRGGBB pixels to rounded grayscale bytes, ignoring alpha.
fn grayscale(pixels: vec32, gray: buf)
    requires len(gray) == len(pixels);
    modifies gray;
    ghost ensures forall(
        k in 0..len(gray),
        gray[k] == (
            77 * ((pixels[k] >> 16) & 255) + 150 * ((pixels[k] >> 8) & 255) + 29 * (pixels[k] & 255) + 128
        ) >> 8
    );
{
    for i in 0..len(pixels)
        ghost invariant forall(
            k in 0..i,
            gray[k] == (
                77 * ((pixels[k] >> 16) & 255) + 150 * ((pixels[k] >> 8) & 255) + 29 * (
                    pixels[k] & 255
                ) + 128
            ) >> 8
        );
    {
        let color = pixels[i];
        let red = (color >> 16) & 255;
        let green = (color >> 8) & 255;
        let blue = color & 255;
        gray[i] = (red * 77 + green * 150 + blue * 29 + 128) >> 8;
    }
}

fn main() {
    let pixels = vec32(257);
    let gray = buf(len(pixels));
    pixels[0] = 0xffff0000;
    pixels[1] = 0xff00;
    pixels[2] = 0xff;
    pixels[256] = 0xffffffff;
    grayscale(pixels, gray);
    assert(gray[0] == 77 && gray[1] == 149 && gray[2] == 29);
    assert(gray[255] == 0 && gray[256] == 255);
}
