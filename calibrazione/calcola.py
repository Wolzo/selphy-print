"""Dalle letture della griglia ai valori da inserire in Impostazioni.

Uso:  python calcola.py SINISTRA SU DESTRA GIU
      (mm dal bordo del file dove cade il bordo visibile dopo lo strappo, anche con decimali:
       es. tra la tacca 4 e la 5 -> 4.5)

Esempio con la stampante usata per sviluppare il programma:
      python calcola.py 4.4 3.4 5.25 2.7
"""
import sys

W, H = 1748, 1181
K = 300 / 25.4
PAPER_W, PAPER_H = 148.0, 100.0     # area visibile della cartolina dopo lo strappo, in mm


def main(argv):
    if len(argv) != 4:
        print(__doc__); return 1
    l, t, r, b = (float(v.replace(",", ".")) for v in argv)
    px = [v * K for v in (l, t, r, b)]
    vis_w = W - px[0] - px[2]
    vis_h = H - px[1] - px[3]
    sx = PAPER_W / (vis_w / K)
    sy = PAPER_H / (vis_h / K)
    print(f"Taglio sinistra (px): {px[0]:.1f}")
    print(f"Taglio su (px):       {px[1]:.1f}")
    print(f"Taglio destra (px):   {px[2]:.1f}")
    print(f"Taglio giu' (px):     {px[3]:.1f}")
    print(f"Ingrandimento orizzontale: {sx:.4f}")
    print(f"Ingrandimento verticale:   {sy:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
