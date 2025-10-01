#tramos_ff {
  line-color: #4A90E2;
  line-width: 1.5;
  [zoom >= 10] { line-width: 2; }
  [zoom >= 14] { line-width: 3; }
  [tipo = "autovia"] { line-color: #d24; }
}

#manzanas {
  polygon-fill: #f2efe9;
  polygon-opacity: 0.9;
  [zoom >= 15] { outline-color: #bbbbbb; outline-width: 0.5; }
}

