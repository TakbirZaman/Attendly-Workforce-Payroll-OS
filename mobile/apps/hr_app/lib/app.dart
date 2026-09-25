import 'package:flutter/material.dart';
import 'package:attendly_core/theme/app_theme.dart';
import 'package:go_router/go_router.dart';

class HrApp extends StatelessWidget {
  const HrApp({super.key});
  @override
  Widget build(BuildContext context) {
    final router = GoRouter(routes: [
      GoRoute(path: '/', builder: (_, __) => const Scaffold(body: Center(child: Text('Attendly HR — Approvals • Monitoring • Reports')))),
      GoRoute(path: '/approvals', builder: (_, __) => const Scaffold(body: Center(child: Text('Approvals Inbox — leave/expense/loan unified')))),
    ]);
    return MaterialApp.router(routerConfig: router, theme: AppTheme.light(seed: const Color(0xFF1E40AF)), title: 'Attendly HR');
  }
}
