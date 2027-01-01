import 'package:flutter_test/flutter_test.dart';
import 'package:halo_stack/pantallas/seccion_ajustes.dart';
import 'package:halo_stack/servicios/fallos.dart';
import 'package:material_ui/material_ui.dart';

Widget _app(List<Widget> hijos) => MaterialApp(
      home: Scaffold(
        body: ListView(children: [
          SeccionAjustes(clave: 'ajustes-x', titulo: const Text('Seccion'), color: Colors.amber, hijos: hijos),
        ]),
      ),
    );

void main() {
  testWidgets('una seccion con cuadros de texto se abre, se cierra y se vuelve a abrir sin romperse', (t) async {
    await t.pumpWidget(_app(const [TextField(), TextField()]));
    for (var i = 0; i < 3; i++) {
      await t.tap(find.text('Seccion'));
      await t.pumpAndSettle();
      expect(t.takeException(), isNull);
    }
    expect(find.byType(TextField), findsNWidgets(2));
  });

  testWidgets('lo plegable de adentro no se abre solo al abrir la seccion', (t) async {
    await t.pumpWidget(_app(const [
      ExpansionTile(title: Text('Cosas'), children: [Text('una cosa')]),
    ]));
    await t.tap(find.text('Seccion'));
    await t.pumpAndSettle();
    expect(find.text('Cosas'), findsOneWidget);
    expect(find.text('una cosa'), findsNothing);
  });

  testWidgets('lo que se rompe deja un aviso chico, tambien dentro de una lista', (t) async {
    final antes = ErrorWidget.builder;
    ErrorWidget.builder = Fallos.aviso;
    await t.pumpWidget(MaterialApp(
      home: ListView(children: [Builder(builder: (_) => throw StateError('roto'))]),
    ));
    ErrorWidget.builder = antes;
    expect(t.takeException(), isStateError);
    expect(find.textContaining('no se pudo mostrar'), findsOneWidget);
    expect(t.getSize(find.textContaining('no se pudo mostrar')).height, lessThan(200));
  });

  test('cada fallo se le cuenta a la PC una sola vez, y con un tope', () async {
    final llegaron = <Map<String, dynamic>>[];
    final f = Fallos((d) async => llegaron.add(d));
    f.contar(FlutterErrorDetails(exception: StateError('uno')));
    f.contar(FlutterErrorDetails(exception: StateError('uno')));
    expect(llegaron, hasLength(1));
    expect(llegaron.single['que'], contains('uno'));
    for (var i = 0; i < 50; i++) {
      f.contar(FlutterErrorDetails(exception: StateError('otro $i')));
    }
    expect(llegaron, hasLength(Fallos.tope));
  });

  test('sin conexion con la PC no causa otro fallo, y se le cuenta despues, sin insistir para siempre', () async {
    var hay = false, veces = 0;
    final f = Fallos((d) async {
      veces++;
      if (!hay) throw StateError('sin conexion');
    });
    final x = FlutterErrorDetails(exception: StateError('x'));
    f.contar(x);
    await Future<void>.delayed(Duration.zero);
    hay = true;
    f.contar(x);
    await Future<void>.delayed(Duration.zero);
    f.contar(x);
    expect(veces, 2);
    hay = false;
    for (var i = 0; i < 50; i++) {
      f.contar(FlutterErrorDetails(exception: StateError('y')));
      await Future<void>.delayed(Duration.zero);
    }
    expect(veces, Fallos.tope);
  });

  test('no viaja el texto que se estaba leyendo', () {
    final llegaron = <Map<String, dynamic>>[];
    Fallos((d) async => llegaron.add(d))
        .contar(const FlutterErrorDetails(exception: FormatException('mal escrito', 'algo privado')));
    expect('${llegaron.single}', allOf(contains('mal escrito'), isNot(contains('privado'))));
  });
}
