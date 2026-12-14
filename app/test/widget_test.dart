import 'package:flutter_test/flutter_test.dart';
import 'package:halo_stack/servicios/lc3.dart';
import 'dart:typed_data';

void main() {
  test('el detector corta cuando no hablas', () {
    final d = DetectorSilencio(sinVoz: 1);
    expect(d.agregar(Uint8List(16000 * 2 * 2)), isTrue);
    expect(d.hablo, isFalse);
  });
}
