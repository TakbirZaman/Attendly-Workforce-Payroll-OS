import 'package:flutter/material.dart';
import 'package:attendly_core/theme/app_theme.dart';
import 'package:go_router/go_router.dart';

class EmployeeApp extends StatelessWidget {
  const EmployeeApp({super.key});
  @override
  Widget build(BuildContext context) {
    final router = GoRouter(routes: [
      GoRoute(path: '/', builder: (_, __) => const Scaffold(body: Center(child: Text('Attendly Employee — Attend • Leave • Payslip')))),
      GoRoute(path: '/payslip', builder: (_, __) => const Scaffold(body: Center(child: Text('Payslip Viewer — signed S3 URL + SfPdfViewer')))),
    ]);
    return MaterialApp.router(routerConfig: router, theme: AppTheme.light(), title: 'Attendly Employee');
  }
}
