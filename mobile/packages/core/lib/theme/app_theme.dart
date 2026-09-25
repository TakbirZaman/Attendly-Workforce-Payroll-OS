import 'package:flutter/material.dart';

class AppTheme {
  static ThemeData light({Color seed = const Color(0xFF0F766E)}) {
    final scheme = ColorScheme.fromSeed(seedColor: seed, brightness: Brightness.light);
    return ThemeData(colorScheme: scheme, useMaterial3: true, appBarTheme: AppBarTheme(backgroundColor: scheme.surface));
  }
}
